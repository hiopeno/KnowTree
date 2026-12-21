"""KnowTree: personal dynamic knowledge tree and companion learning tool."""

from pathlib import Path

__version__ = "0.1.0"
REPO_ROOT: Path = Path(__file__).resolve().parents[2]
DEFAULT_RSSHUB_DIR: Path = REPO_ROOT / "RSSHub"

__all__ = ["__version__", "REPO_ROOT", "DEFAULT_RSSHUB_DIR"]
