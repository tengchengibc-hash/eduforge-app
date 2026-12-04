"""EduForge 零代码教育软件工厂包。"""

from pathlib import Path

__version__ = "1.0.0"


def get_project_root() -> Path:
    """返回工程根目录路径。"""
    return Path(__file__).resolve().parent.parent


def get_templates_dir(root: Path | None = None) -> Path:
    """返回前端与学生端母版目录路径。"""
    base = root if root is not None else get_project_root()
    return base / "templates"


def get_workspace_dir(root: Path | None = None) -> Path:
    """返回本地运行期工作区目录，并确保子目录存在。"""
    base = root if root is not None else get_project_root()
    ws = base / "workspace"
    (ws / "library").mkdir(parents=True, exist_ok=True)
    (ws / "courses").mkdir(parents=True, exist_ok=True)
    return ws


def get_dist_dir(root: Path | None = None) -> Path:
    """返回 GitHub Pages 静态站点打包目录，并确保子目录存在。"""
    base = root if root is not None else get_project_root()
    dist = base / "dist"
    (dist / "courses").mkdir(parents=True, exist_ok=True)
    return dist
