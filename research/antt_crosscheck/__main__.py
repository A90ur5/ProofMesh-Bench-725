"""Run the optional AnTT receipt adapter without re-importing its module."""

from . import main


if __name__ == "__main__":
    raise SystemExit(main())
