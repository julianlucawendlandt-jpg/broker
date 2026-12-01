"""The generic REST connector (`rest`): one file, or pages of JSON records.

    {"url": "https://api.example.com/v1/runs",
     "query": {"status": "done"},                    static; strings or numbers
     "headers": {"Accept": "application/json"},      static; never Authorization, Cookie or
                                                     the auth header (secrets only via auth)
     "auth": {"kind": "bearer"},                     none | bearer | header (name) | query (name)
     "format": "json",                               json | file
     "json": {"records": "/data",                    pointer to the records of a page; "" =
                                                     the whole body is one record
              "pagination": {"kind": "cursor", "cursor": "/next_cursor", "param": "cursor"},
              "max_pages": 1000,                     reaching it fails the pull (PULL_LIMIT)
              "keep_pages": true,                    also keep every body as
                                                     pages/<pull id>/<000001>.json
              "mode": "append",                      replace (default) | append (needs key)
              "key": "/id"},
     "file": {"output": "data.csv"}}                 format "file": where the body is saved

Pagination: `none`; `cursor` (pointer to the next cursor, the query parameter to send it in;
stops at a missing, null or "" cursor); `page` (`param`, `start`, optional `size_param` and
`size`; stops at an empty page or one shorter than `size`); `link` (the RFC 8288 rel="next"
link).

Outputs: `records.jsonl` (canonical JSON Lines; replace: this pull's records in fetch order,
duplicates kept; append: the parent's lines byte for byte, then the new keys) or the file. In
append mode the parent's `pages/` files are carried. A record the API changed after it was first
pulled keeps its first version. The acquisition fields are the whole config; the secret is not
among them, so rotating a key starts no new lineage.
"""
from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from typing import Any

import httpx

from . import jsonptr
from .base import PullContext, PullResult
from .errors import PullFormat, PullLimit
from .http import Auth, Response
from .records import jsonl_line, merge_keyed

KEYS = {"url", "query", "headers", "auth", "format", "json", "file"}
JSON_KEYS = {"records", "pagination", "max_pages", "keep_pages", "mode", "key"}
AUTH_KINDS = ("none", "bearer", "header", "query")
PAGINATION = {"none": set(), "cursor": {"cursor", "param"},
              "page": {"param", "start", "size_param", "size"}, "link": set()}
FORBIDDEN_HEADERS = ("authorization", "cookie")
RECORDS = "records.jsonl"
PAGES = "pages"
MAX_PAGES = 1000


def _relpath_problems(value: Any, where: str) -> list[str]:
    if not isinstance(value, str) or not value:
        return [f"{where}: a relative path is required"]
    parts = value.split("/")
    if value.startswith("/") or "\\" in value or ":" in value or any(
            p in ("", ".", "..") for p in parts):
        return [f"{where}: {value!r} is not a relative path with '/' separators"]
    if value == "manifest.toml" or parts[0] == PAGES:
        return [f"{where}: {value!r} is reserved"]
    return []


def _name(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


class RestConnector:
    kind = "rest"
    version = "1"

    # --- Config --------------------------------------------------------------------------------

    def check_config(self, config: Mapping[str, Any]) -> list[str]:
        if not isinstance(config, Mapping):
            return ["the config is not an object"]
        problems = [f"unknown keys: {sorted(set(config) - KEYS)}"] if set(config) - KEYS else []
        url = config.get("url")
        try:
            parsed = httpx.URL(url) if isinstance(url, str) else None
        except httpx.InvalidURL:
            parsed = None
        if parsed is None or parsed.scheme not in ("http", "https") or not parsed.host:
            problems.append("url: an http or https URL is required")
        elif parsed.userinfo:
            problems.append("url: credentials belong in auth, not in the URL")
        query = config.get("query", {})
        if not isinstance(query, Mapping) or not all(
                isinstance(v, str | int | float) and not isinstance(v, bool)
                for v in query.values()):
            problems.append("query: an object of strings or numbers")
        auth = config.get("auth", {"kind": "none"})
        kind = auth.get("kind") if isinstance(auth, Mapping) else None
        if kind not in AUTH_KINDS:
            problems.append(f"auth.kind: one of {', '.join(AUTH_KINDS)}")
        elif kind in ("header", "query") and not _name(auth.get("name")):
            problems.append(f"auth.name: the {kind} name is required for auth.kind {kind}")
        elif set(auth) - {"kind", "name"} or (kind in ("none", "bearer") and "name" in auth):
            problems.append("auth: only kind, and name for kind header or query")
        headers = config.get("headers", {})
        if not isinstance(headers, Mapping) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in headers.items()):
            problems.append("headers: an object of strings")
        else:
            banned = set(FORBIDDEN_HEADERS)
            if kind == "header" and _name(auth.get("name")):
                banned.add(str(auth["name"]).lower())
            problems += [f"headers: {k!r} is not allowed (secrets go through auth)"
                         for k in headers if k.lower() in banned]
        fmt = config.get("format")
        if fmt == "file":
            spec = config.get("file")
            if "json" in config:
                problems.append("json: only for format json")
            if not isinstance(spec, Mapping) or set(spec) != {"output"}:
                problems.append('file: {"output": <relative path>} is required for format file')
            else:
                problems += _relpath_problems(spec["output"], "file.output")
        elif fmt == "json":
            if "file" in config:
                problems.append("file: only for format file")
            problems += self._json_problems(config.get("json"))
        else:
            problems.append("format: json or file")
        return problems

    @staticmethod
    def _json_problems(spec: Any) -> list[str]:
        if not isinstance(spec, Mapping):
            return ["json: an object is required for format json"]
        problems = [f"json: unknown keys: {sorted(set(spec) - JSON_KEYS)}"] \
            if set(spec) - JSON_KEYS else []
        if "records" not in spec:
            problems.append("json.records: a JSON pointer is required")
        else:
            problems += jsonptr.problems(spec["records"], "json.records")
        pagination = spec.get("pagination", {"kind": "none"})
        kind = pagination.get("kind") if isinstance(pagination, Mapping) else None
        if kind not in PAGINATION:
            problems.append(f"json.pagination.kind: one of {', '.join(PAGINATION)}")
        else:
            extra = set(pagination) - {"kind"} - PAGINATION[kind]
            if extra:
                problems.append(f"json.pagination: unknown keys for {kind}: {sorted(extra)}")
            if kind == "cursor":
                problems += jsonptr.problems(pagination.get("cursor"), "json.pagination.cursor")
                if not _name(pagination.get("param")):
                    problems.append("json.pagination.param: the query parameter is required")
            if kind == "page":
                if not _name(pagination.get("param")):
                    problems.append("json.pagination.param: the query parameter is required")
                if not _integer(pagination.get("start")):
                    problems.append("json.pagination.start: an integer is required")
                if "size_param" in pagination and not _name(pagination["size_param"]):
                    problems.append("json.pagination.size_param: a query parameter name")
                if "size" in pagination and not (_integer(pagination["size"])
                                                 and pagination["size"] > 0):
                    problems.append("json.pagination.size: a positive integer")
                if "size_param" in pagination and "size" not in pagination:
                    problems.append("json.pagination.size: required with size_param")
        max_pages = spec.get("max_pages", MAX_PAGES)
        if not (_integer(max_pages) and max_pages > 0):
            problems.append("json.max_pages: a positive integer")
        if not isinstance(spec.get("keep_pages", True), bool):
            problems.append("json.keep_pages: true or false")
        mode = spec.get("mode", "replace")
        if mode not in ("replace", "append"):
            problems.append("json.mode: replace or append")
        if mode == "append" and "key" not in spec:
            problems.append("json.key: a JSON pointer is required for mode append")
        if "key" in spec:
            problems += jsonptr.problems(spec["key"], "json.key")
        return problems

    def needs_secret(self, config: Mapping[str, Any]) -> bool:
        return dict(config.get("auth", {})).get("kind", "none") != "none"

    def merges(self, config: Mapping[str, Any]) -> bool:
        return (config.get("format") == "json"
                and dict(config.get("json", {})).get("mode", "replace") == "append")

    def outputs(self, config: Mapping[str, Any]) -> tuple[str, ...]:
        if config.get("format") == "file":
            return (str(config["file"]["output"]),)
        return (RECORDS,)

    def acquisition_fields(self, config: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(config)

    def default_template(self, config: Mapping[str, Any], name: str) -> str | None:
        return None

    # --- Pull ----------------------------------------------------------------------------------

    def _auth(self, ctx: PullContext) -> Auth | None:
        spec = dict(ctx.config.get("auth", {"kind": "none"}))
        kind = spec.get("kind", "none")
        if kind == "none":
            return None
        if not ctx.secret:
            raise ValueError("the source has no secret")
        url = str(ctx.config["url"])
        if kind == "bearer":
            return Auth.for_url("header", "Authorization", f"Bearer {ctx.secret}", url)
        return Auth.for_url("header" if kind == "header" else "query", str(spec["name"]),
                            ctx.secret, url)

    def pull(self, ctx: PullContext) -> PullResult:
        ctx.http.authorize(self._auth(ctx))
        config = ctx.config
        query = {k: str(v) for k, v in dict(config.get("query", {})).items()}
        headers = dict(config.get("headers", {}))
        if config["format"] == "file":
            response = ctx.http.get(str(config["url"]), params=query, headers=headers)
            target = os.path.join(ctx.out_dir, *str(config["file"]["output"]).split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(response.content)
            return PullResult(state={}, stats={"bytes": len(response.content)})
        return self._pull_json(ctx, query, headers)

    def _pages(self, ctx: PullContext, query: Mapping[str, str],
               headers: Mapping[str, str]) -> Iterator[tuple[int, Response, Any]]:
        """(page number from 1, response, its JSON body) of every page; PullLimit when a page
        beyond max_pages would follow."""
        spec = dict(ctx.config["json"])
        pagination = dict(spec.get("pagination", {"kind": "none"}))
        kind = pagination["kind"]
        max_pages = int(spec.get("max_pages", MAX_PAGES))
        url, params = str(ctx.config["url"]), dict(query)
        if kind == "page":
            number = int(pagination["start"])
            params[pagination["param"]] = str(number)
            if "size_param" in pagination:
                params[pagination["size_param"]] = str(pagination["size"])
        page = 0
        while True:
            page += 1
            response = ctx.http.get(url, params=params, headers=headers)
            body = response.json()
            yield page, response, body
            if kind == "none":
                return
            if kind == "cursor":
                cursor = jsonptr.resolve(body, pagination["cursor"], None)
                if cursor is None or cursor == "":
                    return
                if not isinstance(cursor, str | int) or isinstance(cursor, bool):
                    raise PullFormat(f"page {page} ({response.url}): the cursor at "
                                     f"{pagination['cursor']!r} is not a string or number")
                params = {**params, pagination["param"]: str(cursor)}
            elif kind == "page":
                records = _records(body, spec["records"], page, response.url)
                if not records or ("size" in pagination
                                   and len(records) < int(pagination["size"])):
                    return
                number += 1
                params = {**params, pagination["param"]: str(number)}
            else:
                following = response.links.get("next", {}).get("url")
                if not following:
                    return
                url, params = str(httpx.URL(response.url).join(following)), {}
            if page == max_pages:
                raise PullLimit(f"the source has more than json.max_pages = {max_pages} pages; "
                                "nothing was kept")

    def _pull_json(self, ctx: PullContext, query: Mapping[str, str],
                   headers: Mapping[str, str]) -> PullResult:
        spec = dict(ctx.config["json"])
        keep = bool(spec.get("keep_pages", True))
        found: list[Any] = []
        pages = 0
        for page, response, body in self._pages(ctx, query, headers):
            pages = page
            found += _records(body, spec["records"], page, response.url)
            if keep:
                target = os.path.join(ctx.out_dir, PAGES, ctx.pull_id, f"{page:06d}.json")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as fh:
                    fh.write(response.content)
            ctx.progress(f"{page} pages, {len(found)} records",
                         {"pages": page, "records": len(found)})
        target = os.path.join(ctx.out_dir, RECORDS)
        if spec.get("mode", "replace") == "replace":
            with open(target, "wb") as fh:
                for record in found:
                    fh.write(jsonl_line(record))
            return PullResult(state={}, stats={"pages": pages, "records": len(found)})
        parent = ctx.parent
        carried: tuple[str, ...] = ()
        try:
            with open(target, "wb") as out:
                if parent is not None and RECORDS in parent.relpaths():
                    with parent.open(RECORDS) as fh:
                        counts = merge_keyed(fh, found, spec["key"], out)
                else:
                    counts = merge_keyed(None, found, spec["key"], out)
        except ValueError as err:
            raise PullFormat(str(err)) from None
        if parent is not None:
            carried = tuple(p for p in parent.relpaths() if p.split("/", 1)[0] == PAGES)
        return PullResult(state={}, carried=carried,
                          stats={"pages": pages, "records": len(found),
                                 "new": counts["added"], "total": counts["kept"] +
                                 counts["added"]})


def _integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _records(body: Any, pointer: str, page: int, url: str) -> list[Any]:
    if pointer == "":
        return [body]
    found = jsonptr.resolve(body, pointer, None)
    if not isinstance(found, list):
        shown = "nothing" if found is None else type(found).__name__
        raise PullFormat(f"page {page} ({url}): json.records {pointer!r} is not an array "
                         f"(found {shown})")
    return found


