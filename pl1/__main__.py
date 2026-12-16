"""Entry point for python -m pl1."""

import multiprocessing
import os

# Limit nested BLAS pools in desktop workers without changing user/system config.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from pl1.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
