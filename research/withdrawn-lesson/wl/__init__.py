"""Withdrawn-lesson study (../SPEC.md). Reuses P0's model client, tools, ledger and API-server
shell from ../p0-governed-lesson without changing them."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
P0_ROOT = ROOT.parent / "p0-governed-lesson"
if str(P0_ROOT) not in sys.path:
    sys.path.insert(0, str(P0_ROOT))
