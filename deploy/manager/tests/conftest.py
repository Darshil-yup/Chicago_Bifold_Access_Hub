import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
for p in (REPO / "deploy" / "manager", REPO / "deploy" / "installer", REPO / "deploy" / "database-changes", REPO / "access-hub", REPO):
    sys.path.insert(0, str(p))
