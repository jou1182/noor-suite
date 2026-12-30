"""The e2e thread reuses the home's synthetic app fixtures."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "platforms" / "nmis", ROOT / "platforms" / "nmis" / "tests",
              ROOT / "packages" / "noor_identity", ROOT / "packages" / "noor_sso" / "python",
              ROOT / "samples" / "synthetic" / "tender-001"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from app_fixtures import *  # noqa: E402,F401,F403
