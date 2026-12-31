"""Where Data, Archives and Plugins are: beside the program, or where home.json says.
The installer (Rust/Installer) writes home.json when the program's own folder is not for writing."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / 'home.json'


def places():
    try:
        value = json.loads(FILE.read_text(encoding='utf-8-sig'))
        folder = Path(os.path.expandvars(value.get('home') or ROOT))
        if not folder.is_absolute():
            raise ValueError(folder)
        return folder, value.get('beta1')
    except FileNotFoundError:
        return ROOT, None
    except (OSError, ValueError, AttributeError, TypeError):
        return FILE, None  # never another, empty catalogue: the start stops and names this file


HOME, BETA1 = places()  # BETA1: the settings of the older program, found by the installer
