"""Writes small.zip, its description and the key of the tests. The private key is made here and thrown away."""
import json, sys, tempfile, zipfile
from pathlib import Path
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parents[2] / 'Tools'))
import describe_release as d
with tempfile.TemporaryDirectory() as work:
    work = Path(work)
    d.new_key(work / 'k.pem', here / 'test-key.pub')
    with zipfile.ZipFile(work / 'old.zip', 'w') as z:
        z.writestr('A/start.pyw', 'x'); z.writestr('A/Core/old.py', 'x')
    with zipfile.ZipFile(here / 'small.zip', 'w', zipfile.ZIP_DEFLATED) as z:
        z.writestr('A/', '')
        z.writestr('A/release.json', json.dumps(dict(tag='beta2.1', published='2027-01-05T10:00:00+00:00')))
        z.writestr('A/start.pyw', "print('Здравей')\n" * 20)
        z.writestr('A/Core/app.py', 'app = 1\n')
        z.writestr('A/Core/empty.py', '')
        z.writestr('A/docs/Помощ с интервал.md', 'текст\n' * 50)
        z.writestr('A/Rust/Core.dll', bytes(range(256)) * 40, zipfile.ZIP_STORED)
    (work / 'news.json').write_text(json.dumps(dict(bg=['Нов инсталатор'], en=['New installer'])), encoding='utf-8')
    d.describe(here / 'small.zip', work / 'k.pem', work / 'news.json', [work / 'old.zip'])
