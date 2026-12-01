"""The HTTP client of every pull (`HttpClient`), on httpx without automatic redirects.

- Byte limits: a response body is streamed and counted against `max_response_bytes` and the
  pull's shared `Budget`; past either, PullTooLarge.
- Retries: up to 3, on connection errors, timeouts, HTTP 429 and every 5xx, after 1, 2 and 4 s,
  or after the response's Retry-After seconds (at most 60). Other 4xx fail at once.
- Egress, before every request and every redirect: `https` only (`http` with
  allow_insecure_http); every address the host resolves to (an IPv4-mapped IPv6 address
  unwrapped) must be global, unless allow_private_hosts. That refuses loopback, private,
  link-local (so the 169.254.169.254 metadata address), multicast, reserved and unspecified
  addresses. Redirects are followed by hand, at most 5, each target checked again.
- Credentials: an `Auth` is sent only to the origin it names. A redirect to another origin
  arrives without the auth header or query parameter, so a secret never reaches a host the
  source does not name.
- Redaction: errors read "GET <url>: HTTP <code> <reason>" with the auth query parameter's
  value as ***; headers are never logged. httpx itself logs every request URL, query string
  included, at INFO on its logger "httpx"; this module sets that logger to WARNING, so an auth
  query parameter never reaches a log.

Known limit: httpx resolves the host again when it connects, so a DNS answer that changes
between the check and the connection (DNS rebinding) is not caught; closing that needs an egress
proxy. Proxy settings of the environment are ignored (`trust_env=False`).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import socket
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from .errors import EgressRefused, PullFormat, PullTimeout, PullTooLarge, UpstreamError

# httpx logs "HTTP Request: GET <url> ..." at INFO, the URL with its query, so with a query
# auth parameter the secret itself: only its warnings and errors may pass.
logging.getLogger("httpx").setLevel(logging.WARNING)

RETRIES = 3
BACKOFF = (1.0, 2.0, 4.0)
MAX_RETRY_AFTER = 60.0
MAX_REDIRECTS = 5
REDIRECTS = (301, 302, 303, 307, 308)
CHUNK = 1 << 16
Origin = tuple[str, str, int]


def origin(url: httpx.URL) -> Origin:
    port = url.port or {"https": 443, "http": 80}.get(url.scheme, 0)
    return url.scheme, url.host.lower(), port


@dataclass(frozen=True)
class Auth:
    """A credential: header `name: value` or query parameter `name=value`, sent only to
    `origin`."""
    kind: Literal["header", "query"]
    name: str
    value: str = field(repr=False)
    origin: Origin

    @classmethod
    def for_url(cls, kind: Literal["header", "query"], name: str, value: str,
                url: str) -> Auth:
        return cls(kind=kind, name=name, value=value, origin=origin(httpx.URL(url)))


class Budget:
    """The bytes all responses of one pull may have together."""

    def __init__(self, limit: int):
        self.limit, self.used = limit, 0

    def take(self, n: int) -> None:
        self.used += n
        if self.used > self.limit:
            raise PullTooLarge(f"the pull fetched more than {self.limit} bytes")


@dataclass(frozen=True)
class Response:
    url: str                                 # without the auth query parameter
    status: int
    headers: Mapping[str, str]
    content: bytes
    links: Mapping[str, Mapping[str, str]]   # RFC 8288 Link header, by rel

    def json(self) -> Any:
        try:
            return json.loads(self.content)
        except ValueError:
            raise PullFormat(f"GET {self.url}: the response is not JSON") from None


class HttpClient:
    """One pull's client. `deadline_passed()` is checked before every request (PullTimeout);
    `sleep` and `resolve` (socket.getaddrinfo) and the httpx `transport` are replaceable in
    tests."""

    def __init__(self, *, timeout: float, max_response_bytes: int, budget: Budget,
                 allow_private_hosts: bool = False, allow_insecure_http: bool = False,
                 deadline_passed: Callable[[], bool] = lambda: False,
                 sleep: Callable[[float], None] = time.sleep,
                 resolve: Callable[..., list] = socket.getaddrinfo,
                 transport: httpx.BaseTransport | None = None):
        self.max_response_bytes, self.budget = max_response_bytes, budget
        self.allow_private_hosts, self.allow_insecure_http = allow_private_hosts, \
            allow_insecure_http
        self.deadline_passed, self._sleep, self._resolve = deadline_passed, sleep, resolve
        self.auth: Auth | None = None
        self._client = httpx.Client(follow_redirects=False, timeout=timeout, trust_env=False,
                                    transport=transport)

    def authorize(self, auth: Auth | None) -> None:
        """Send `auth` with every request to its origin from now on."""
        self.auth = auth

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # --- Requests ------------------------------------------------------------------------------

    def get_json(self, url: str, *, params: Mapping[str, Any] | None = None,
                 headers: Mapping[str, str] | None = None) -> Any:
        return self.get(url, params=params, headers=headers).json()

    def get(self, url: str, *, params: Mapping[str, Any] | None = None,
            headers: Mapping[str, str] | None = None) -> Response:
        """A 2xx response to GET url (with params), following redirects. UpstreamError for any
        other status or a transport failure after the retries; EgressRefused, PullTimeout,
        PullTooLarge."""
        try:
            target = httpx.URL(url)
        except (httpx.InvalidURL, TypeError) as err:
            raise UpstreamError(f"GET {url!r}: not a URL ({err})") from None
        if params:
            target = target.copy_merge_params({k: str(v) for k, v in params.items()})
        for _ in range(MAX_REDIRECTS + 1):
            response = self._send(target, headers or {})
            if isinstance(response, Response):
                return response
            status, location = response
            if not location:
                raise UpstreamError(f"GET {self._display(target)}: HTTP {status} without a "
                                    "Location")
            following = target.join(location)
            if (self.auth is not None and self.auth.kind == "query"
                    and origin(following) != self.auth.origin):
                following = following.copy_remove_param(self.auth.name)
            target = following
        raise UpstreamError(f"GET {self._display(target)}: more than {MAX_REDIRECTS} redirects")

    def _display(self, url: httpx.URL) -> str:
        """The URL for messages: no user info, the auth query parameter's value as ***."""
        if url.userinfo:
            url = url.copy_with(username=None, password=None)
        if self.auth is not None and self.auth.kind == "query" and self.auth.name in url.params:
            url = url.copy_set_param(self.auth.name, "***")
        return str(url)

    def _check(self, url: httpx.URL) -> None:
        if url.scheme != "https" and not (url.scheme == "http" and self.allow_insecure_http):
            raise EgressRefused(f"GET {self._display(url)}: only https is allowed"
                                + ("" if url.scheme != "http" else
                                   " (http needs allow_insecure_http)"))
        if not url.host:
            raise EgressRefused(f"GET {self._display(url)}: no host")
        if self.allow_private_hosts:
            return
        try:
            infos = self._resolve(url.host, origin(url)[2], type=socket.SOCK_STREAM)
        except (socket.gaierror, UnicodeError) as err:
            raise UpstreamError(f"GET {self._display(url)}: cannot resolve {url.host}: {err}") \
                from None
        for info in infos:
            address = ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
                address = address.ipv4_mapped
            if not address.is_global:
                raise EgressRefused(f"GET {self._display(url)}: {url.host} resolves to "
                                    f"{address}, which is not a public address (private hosts "
                                    "need allow_private_hosts)")

    def _send(self, url: httpx.URL,
              headers: Mapping[str, str]) -> Response | tuple[int, str | None]:
        """The 2xx Response, or (status, Location) of a redirect, after retries."""
        send_headers = dict(headers)
        send_url = url
        if self.auth is not None and origin(url) == self.auth.origin:
            if self.auth.kind == "header":
                send_headers[self.auth.name] = self.auth.value
            else:
                send_url = url.copy_set_param(self.auth.name, self.auth.value)
        shown = self._display(url)
        for attempt in range(RETRIES + 1):
            if self.deadline_passed():
                raise PullTimeout(f"the pull ran out of time before GET {shown}")
            self._check(url)
            wait = BACKOFF[min(attempt, len(BACKOFF) - 1)]
            try:
                with self._client.stream("GET", send_url, headers=send_headers) as r:
                    if r.status_code in REDIRECTS:
                        return r.status_code, r.headers.get("location")
                    if 200 <= r.status_code < 300:
                        return Response(url=shown, status=r.status_code, headers=dict(r.headers),
                                        content=self._read(r, shown),
                                        links={k: dict(v) for k, v in r.links.items()})
                    retry = r.status_code == 429 or r.status_code >= 500
                    failure = f"GET {shown}: HTTP {r.status_code} {r.reason_phrase}".rstrip()
                    after = _retry_after(r.headers.get("retry-after"))
            except httpx.TransportError as err:
                retry, after = True, None
                failure = f"GET {shown}: {type(err).__name__}"
            if not retry or attempt == RETRIES:
                raise UpstreamError(failure)
            self._sleep(wait if after is None else after)
        raise AssertionError("unreachable")

    def _read(self, r: httpx.Response, shown: str) -> bytes:
        declared = r.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > \
                self.max_response_bytes:
            raise PullTooLarge(f"GET {shown}: the response has {declared} bytes; the limit is "
                               f"{self.max_response_bytes}")
        body = bytearray()
        for chunk in r.iter_bytes(CHUNK):
            body += chunk
            self.budget.take(len(chunk))
            if len(body) > self.max_response_bytes:
                raise PullTooLarge(f"GET {shown}: the response exceeds "
                                   f"{self.max_response_bytes} bytes")
        return bytes(body)


def _retry_after(value: str | None) -> float | None:
    """Seconds of a Retry-After header in seconds, at most MAX_RETRY_AFTER; None for none or
    an HTTP date."""
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return min(max(seconds, 0.0), MAX_RETRY_AFTER)
