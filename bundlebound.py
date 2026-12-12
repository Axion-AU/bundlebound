#!/usr/bin/env python3
"""Compatibility entry point for ``python3 bundlebound.py``.

The implementation lives in the :mod:`bundlebound` package; use
``python3 -m bundlebound`` or import :mod:`bundlebound.api` from code.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundlebound.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
