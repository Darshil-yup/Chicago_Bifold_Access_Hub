import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(p) for p in (HERE, REPO / "deploy" / "installer", REPO / "deploy" / "database-changes", REPO / "access-hub", REPO)]

from hub_manager.shell import main  # noqa: E402

raise SystemExit(main())
