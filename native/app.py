from __future__ import annotations

import sys
from collections.abc import Sequence

from .bootstrap import run_application


def main(argv: Sequence[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    return run_application(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
