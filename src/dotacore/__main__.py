"""Allow running DotaCore via `python -m dotacore`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
