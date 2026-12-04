"""Run the service on your machine: python run_local.py (reads .env)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from tmview_bridge.server import main  # noqa: E402

main()
