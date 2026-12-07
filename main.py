"""Backward-compatible entry point: `python main.py` runs the CLI."""

from telescrape.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
