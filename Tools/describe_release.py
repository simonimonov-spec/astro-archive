"""Describe the package of a release for the installer (Rust/Installer): its files, what it needs, what is new; signed.

    python Tools/describe_release.py key <private.pem>            once: the project's key; keep a copy of the file
    python Tools/describe_release.py describe <release.package> <private.pem> <news.json> [earlier .zip or .files ...]

news.json: {"bg": ["…"], "en": ["…"]}. The earlier releases tell which files are no longer used.
The package is a ZIP. It and the result, <release>.files, go on GitHub together, in a release of their own (tag files-…),
published before the one with AstroArchiveSetup.exe: that one alone is for people. The private key never goes to GitHub.
"""
import hashlib
import json
from pathlib import Path
import struct
import sys
import zipfile
import zlib

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

PUBLIC = Path(__file__).resolve().parents[1] / 'Rust' / 'Installer' / 'key.pub'
WINDOWS = 17763  # Windows 10 1809, the oldest one of Qt 6.12


def new_key(path, public=PUBLIC):
    key = ec.generate_private_key(ec.SECP256R1())
    with Path(path).open('xb') as out:  # never over an existing key
        out.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    n = key.public_key().public_numbers()
    Path(public).write_text(f'{n.x:064x}{n.y:064x}\n', encoding='ascii', newline='\n')


def names(path):
    """The files of an earlier release, with the ones it had already dropped."""
    if path.suffix == '.files':
        value = json.loads(zlib.decompress(path.read_bytes()[72:], -15))
        return {f[0] for f in value['files']} | set(value['gone'])
    with zipfile.ZipFile(path) as archive:
        return {i.filename.partition('/')[2] for i in archive.infolist() if not i.is_dir()}


def describe(package, private, news, earlier=()):
    package = Path(package)
    files = []
    with package.open('rb') as raw, zipfile.ZipFile(raw) as archive:
        for item in archive.infolist():
            name = item.filename.partition('/')[2]
            if item.is_dir() or not name:
                continue
            if item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError('Непозната компресия: ' + name)
            data = archive.read(item)
            if name == 'release.json':
                identity = json.loads(data)
            raw.seek(item.header_offset + 26)
            offset = item.header_offset + 30 + sum(struct.unpack('<HH', raw.read(4)))
            files.append([name, len(data), hashlib.sha256(data).hexdigest(), offset, item.compress_size,
                          item.compress_type == zipfile.ZIP_DEFLATED])
    files.sort()
    now = {f[0].casefold() for f in files}
    if len(now) != len(files):
        raise ValueError('Два файла се различават само по големи и малки букви.')
    gone = sorted({n for path in earlier for n in names(Path(path)) if n.casefold() not in now})
    news = json.loads(Path(news).read_text(encoding='utf-8'))
    value = dict(tag=identity['tag'], version=identity['tag'].replace('beta', 'Beta ', 1), published=identity['published'],
                 build=WINDOWS, arm=True, package=[package.name, package.stat().st_size], news=[news['bg'], news['en']],
                 files=files, gone=gone)
    plain = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
    c = zlib.compressobj(9, zlib.DEFLATED, -15)
    body = struct.pack('<I', len(plain)) + c.compress(plain) + c.flush()
    key = serialization.load_pem_private_key(Path(private).read_bytes(), None)
    r, s = decode_dss_signature(key.sign(body, ec.ECDSA(hashes.SHA256())))
    target = package.with_suffix('.files')
    target.write_bytes(b'AAF1' + r.to_bytes(32, 'big') + s.to_bytes(32, 'big') + body)
    return target


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'key':
        new_key(sys.argv[2])
    elif len(sys.argv) > 4 and sys.argv[1] == 'describe':
        print(describe(*sys.argv[2:5], sys.argv[5:]))
    else:
        sys.exit(__doc__)
