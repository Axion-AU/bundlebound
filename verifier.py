#!/usr/bin/env python3
"""Compatibility shim: the tool was renamed to Bundlebound.

Existing invocations of ``verifier.py`` keep working; new use should call
``bundlebound.py``. This shim simply delegates to it.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bundlebound import *  # noqa: F401,F403 - re-export for import compatibility
from bundlebound import main

if __name__ == "__main__":
    raise SystemExit(main())
