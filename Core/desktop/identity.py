"""Identity belongs to an installation path, never a shared application title."""
import hashlib
from pathlib import Path


def installation_id(root):
    value = str(Path(root).resolve()).casefold()
    return hashlib.sha256(value.encode('utf-8')).hexdigest()[:32]
