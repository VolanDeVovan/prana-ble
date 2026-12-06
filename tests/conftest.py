"""Shared fixtures.

The protocol tests import ``prana_core`` straight from the integration
directory, so they run without Home Assistant being importable. The tests in
``tests/ha`` need the Home Assistant test harness and skip themselves when it
is missing.
"""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "custom_components" / "prana_ble"))
sys.path.insert(0, str(ROOT))
