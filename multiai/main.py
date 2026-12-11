"""Console entry point (``multiai``)."""

from __future__ import annotations

import os
import sys

from multiai.cli.commands import app


def run() -> None:
    # Make UTF-8 output work on legacy Windows consoles.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure and (stream.encoding or "").lower() not in ("utf-8", "utf8"):
            try:
                reconfigure(encoding="utf-8")
            except (ValueError, OSError):  # pragma: no cover
                pass
    try:
        app()
    except Exception as exc:  # unexpected bug: show a safe message, no locals
        if os.environ.get("MULTIAI_DEBUG"):
            raise
        print(
            f"multiai: unexpected {type(exc).__name__}. Re-run with MULTIAI_DEBUG=1 for a "
            "traceback, and please report it (redact any secrets).",
            file=sys.stderr,
        )
        sys.exit(70)


if __name__ == "__main__":
    run()
