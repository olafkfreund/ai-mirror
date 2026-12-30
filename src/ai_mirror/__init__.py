"""ai-mirror — let an AI agent drive your Hyprland desktop, with a kill switch."""

__version__ = "5.1.0"


def guide(root=None):
    """The path of AGENTS.md: the installed copy, else the checkout's, else None."""
    from pathlib import Path
    root = Path(root) if root else Path(__file__).resolve().parents[2]
    for path in (root / 'share/doc/ai-mirror/AGENTS.md', root / 'AGENTS.md'):
        if path.is_file():
            return str(path)
    return None
