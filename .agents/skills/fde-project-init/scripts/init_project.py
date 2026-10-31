#!/usr/bin/env python3
"""Repository-local entry point; use the same initializer as the workbench API."""

from pathlib import Path
import sys

REPOSITORY = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPOSITORY))

from backend.cli import main  # noqa: E402

if __name__ == "__main__":
    main(["project-init", *sys.argv[1:]])
