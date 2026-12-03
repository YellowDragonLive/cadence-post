"""支持 `python -m cadence_post` 直接调用 CLI。"""

from __future__ import annotations

import sys

from cadence_post.cli import main

if __name__ == "__main__":
    sys.exit(main())
