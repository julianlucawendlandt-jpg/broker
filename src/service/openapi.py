"""Layer 4: the contract file. `python -m service.openapi --out PATH`, or to stdout.

The schema of `create_app()`: JSON with sorted keys, indented by 2, UTF-8 (not escaped to
ASCII), "\\n" line ends and one trailing newline, so two runs give identical bytes. `--out`
writes the file directly; use it where shell redirection re-encodes output (Windows
PowerShell 5 writes UTF-16). The destination is the caller's: no path is built in here.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from .app import create_app


def schema_text() -> str:
    return json.dumps(create_app().openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m service.openapi",
                                     description="Print the service's OpenAPI schema.")
    parser.add_argument("--out", "--output", "-o", dest="output", default=None,
                        help="write to this file, not stdout")
    args = parser.parse_args(argv)
    text = schema_text()
    if args.output is None:
        sys.stdout.buffer.write(text.encode("utf-8"))      # "\n" line ends on every platform
    else:
        with open(args.output, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
