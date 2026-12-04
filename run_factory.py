"""EduForge 独立启动入口，确保任意工作目录下均能正确加载 eduforge 包。"""

from __future__ import annotations

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from eduforge.server import main

if __name__ == "__main__":
    main()
