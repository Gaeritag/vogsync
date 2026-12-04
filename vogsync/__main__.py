"""Run vogsync as a module with python3 -m vogsync."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
