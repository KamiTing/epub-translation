"""Writable provider state must never modify a sealed native package."""
from pathlib import Path


def runtime_dir(root):
    root = Path(root)
    package = root.parent
    if root.name == 'engine' and (package / 'native.json').is_file():
        # Installed sessions use the existing home/.runtime so external MCP
        # clients keep their ticket path across upgrades. Preview runs are
        # separate, beside the engine and outside the sealed payload.
        if (package.name == 'wpf' and package.parent.name == '.runtime'
                and (package / 'installed.version').is_file()):
            return package.parent
        return package / '.runtime'
    return root / '.runtime'
