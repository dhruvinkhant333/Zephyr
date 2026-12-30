"""CLI entrypoint module for Zephyr."""

from zephyr.app import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
