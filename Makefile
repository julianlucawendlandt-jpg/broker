# Shortcuts only (frontend spec R-11); CI does not depend on them. Python runs through uv.
.PHONY: install api web contract test check

install:  ; uv sync && cd frontend && npm ci
api:      ; uv run python -m service --port 8765
web:      ; cd frontend && npm run dev
contract: ; uv run python -m service.openapi --out frontend/openapi.json && cd frontend && npm run api:gen
test:     ; uv run pytest && cd frontend && npm test
check:    ; cd frontend && npm run typecheck && npm run lint && npm run format:check
