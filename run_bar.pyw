"""Launcher used when running from source (no console window).

The autostart entry points here so `src/` lands on sys.path without needing
PYTHONPATH set in the registry.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from claude_usage_bar.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
