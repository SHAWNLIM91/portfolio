"""Console entry point for the frozen printowl backend."""

import sys

from guardian.__main__ import installed_main


if __name__ == "__main__":
    raise SystemExit(installed_main(sys.argv[1:] or ["serve", "--open-browser"]))
