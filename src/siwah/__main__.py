"""Allow `python -m siwah`."""

from .cli.entrypoint import main

if __name__ == "__main__":
    raise SystemExit(main())
