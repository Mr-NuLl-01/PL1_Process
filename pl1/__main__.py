"""Entry point for python -m pl1."""

import multiprocessing

from pl1.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
