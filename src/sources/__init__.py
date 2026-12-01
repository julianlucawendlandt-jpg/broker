"""Connectors: API sources whose pulls the service turns into snapshots (docs/STORAGE.md).

A connector reads an API and writes files into an empty folder; the service stages them, adds
the source's manifest.toml and commits the snapshot like an upload. Connectors are trusted
project code. They never see the storage: a parent snapshot's files come through
`PullContext.parent`, and every request goes through `http.HttpClient`, which enforces the
egress rules and the byte limits.

Modules (imports: the standard library, httpx, `data.steps` (text_class, MAX_TEXT), and the
modules above them; never `storage` or `service`):

    errors    the errors of a pull, each with its Problem code
    jsonptr   RFC 6901 JSON pointers
    records   canonical JSON, JSON Lines, the keyed merge
    redact    flattening of nested values without identifiers and long text
    http      HttpClient: egress checks, retries, redirects, limits
    base      the Connector protocol, PullContext, PullResult, the registry
    rest      the generic REST connector (`rest`)
    n8n       the n8n executions connector (`n8n`)
"""
