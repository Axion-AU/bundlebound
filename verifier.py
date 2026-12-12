#!/usr/bin/env python3
"""Compatibility shim: ``verifier.py`` invocations keep working.

New code should use ``bundlebound.py``, ``python3 -m bundlebound`` or the
:mod:`bundlebound.api` package API.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundlebound import *  # noqa: F401,F403 - re-export for import compatibility
from bundlebound import main

if __name__ == "__main__":
    raise SystemExit(main())
