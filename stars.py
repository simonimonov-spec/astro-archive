"""The star catalogue for Astrometrica, answered from this computer.

Astrometrica 4.10 asks VizieR only over plain http and gives up after a few seconds, while a full field takes
the servers longer. So its settings name this small server, which listens on 127.0.0.1 only. It fetches the
same question over https beforehand and keeps the answer; a second question about the field is answered at once.
"""
from __future__ import annotations
import hashlib, http.server, math, re, threading, urllib.parse, urllib.request
from pathlib import Path
from .site import trusted_context

SOURCES = ('vizier.cfa.harvard.edu', 'vizier.cds.unistra.fr')  # mirrors that hold the whole Gaia catalogue
PATH = '/viz-bin/VizieR'
# The question as Astrometrica 4.10.6.453 asks it with the PS1 and PS2 settings of IASC (Gaia DR1). It asks for a square
# of 20.8 to 24.8 arcminutes, by the rotation of the frames; the prepared one holds them all.
QUESTION = (PATH + '?-out.max=unlimited&-out.form=ascii%20table&-c={place}&-c.eq=J2000&-c.geom=b&-c.r=25.0&-c.u=arcmin'
            '&-out=RA_ICRS&-out=DE_ICRS&-out=pmRA&-out=pmDE&-out=<Gmag>&<Gmag>=<25.1&-source=I/337/')
FEWEST = 30       # fewer stars than this in 24 arcminutes means a mirror without the whole catalogue
PART = 16384      # bytes: a megabyte written to this computer at once stalls in Windows before its end, three times out of four
NEAR = 1 / 60     # degrees: the frames of one set are never exactly on one another
_ROW = re.compile(rb'\d{2,3}\.\d{5,}\s+[+-]?\d{1,2}\.\d{5,}')


def place(ra, dec):
    """Degrees as Astrometrica writes them: „04 22 29.7 +17 13 57“."""
    tenths, seconds = round(ra / 15 * 36000) % 864000, round(abs(dec) * 3600)
    return '%02d %02d %04.1f %s%02d %02d %02d' % (tenths // 36000, tenths // 600 % 60, tenths % 600 / 10, '-' if dec < 0 else '+',
                                                 seconds // 3600, seconds // 60 % 60, seconds % 60)


def question(ra, dec):
    return QUESTION.format(place=urllib.parse.quote(place(ra, dec)))


def _split(path):
    """The place of a question in degrees, the size of its field, and everything else in it."""
    fields = urllib.parse.parse_qsl(path.partition('?')[2], keep_blank_values=True)
    asked = dict(fields)
    parts = asked.get('-c', '').split()
    if len(parts) != 6 or not re.fullmatch(r'\d+(\.\d+)?', asked.get('-c.r', '')) or not path.startswith(PATH + '?'):
        raise ValueError('Непознат въпрос за звезди.')
    h, m, s, d, am, sec = parts
    dec = abs(int(d)) + int(am) / 60 + float(sec) / 3600
    return (int(h) + int(m) / 60 + float(s) / 3600) * 15, -dec if d.startswith('-') else dec, float(asked['-c.r']), sorted(f for f in fields if f[0] not in ('-c', '-c.r'))


class Stars:
    def __init__(self, folder, sources=SOURCES):
        self.folder, self.sources = Path(folder), sources
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock, self.busy, self.server, self.problem = threading.Lock(), {}, None, ''
        self.known = []  # (ra, dec, size, rest, file)
        for file in self.folder.glob('*.html'):
            try:
                self.known.append((*_split(file.with_suffix('.txt').read_text(encoding='utf-8')), file))
            except (OSError, ValueError):
                file.unlink()

    def _kept(self, path):
        ra, dec, size, rest = _split(path)
        for r, d, held, other, file in list(self.known):
            if rest == other and size <= held and abs(d - dec) < NEAR and abs((r - ra + 180) % 360 - 180) * math.cos(math.radians(dec)) < NEAR:
                return file.read_bytes()

    def answer(self, path):
        """The stars for a question: from this computer, or fetched now and kept."""
        body = self._kept(path)
        if body:
            return body
        with self.lock:
            gate = self.busy.setdefault(path, threading.Lock())
        try:
            with gate:  # Astrometrica repeats a slow question; it is fetched once
                return self._kept(path) or self._fetch(path)
        finally:
            with self.lock:
                self.busy.pop(path, None)

    def _fetch(self, path):
        where = _split(path)
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=trusted_context()))
        for host in self.sources:
            try:
                with opener.open(urllib.request.Request(f'https://{host}{urllib.parse.quote(path, safe="/?&=%")}', headers={'User-Agent': 'AstroArchive-IASC/2.0'}), timeout=45) as response:
                    body = response.read(20_000_000)
            except OSError:
                continue
            if len(_ROW.findall(re.sub(rb'<[^>]*>', b'', body))) >= FEWEST:
                file = self.folder / (hashlib.sha256(path.encode()).hexdigest()[:20] + '.html')
                file.with_suffix('.txt').write_text(path, encoding='utf-8')
                file.write_bytes(body)
                self.known.append((*where, file))
                self.problem = ''
                return body
        self.problem = 'Звездният каталог не отговаря (Харвард и Страсбург). Опитай след малко.'
        raise ValueError(self.problem)

    def prepare(self, ra, dec):
        self.answer(question(ra, dec))

    def start(self):
        """Begin to listen; returns the address for the settings of Astrometrica."""
        if self.server is None:
            stars = self

            class Server(http.server.ThreadingHTTPServer):
                allow_reuse_address, daemon_threads = False, True  # never share the port with another program

            class Handler(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    try:
                        code, body = 200, stars.answer(self.path)
                    except (ValueError, OSError):
                        code, body = 502, b'No stars.'
                    try:
                        self.send_response(code)
                        self.send_header('Content-Type', 'text/html')
                        self.send_header('Content-Length', str(len(body)))
                        self.end_headers()
                        for part in range(0, len(body), PART):
                            self.wfile.write(body[part:part + PART])
                    except OSError:  # Astrometrica no longer waits; the answer is kept for its next question
                        pass

                def log_message(self, *_):
                    pass
            kept = self.folder / 'port'  # an Astrometrica that is still open from before asks the same port
            for port in (int(kept.read_text()) if kept.is_file() else 0, 0):
                try:
                    self.server = Server(('127.0.0.1', port), Handler)
                    break
                except OSError:  # taken by another program meanwhile
                    continue
            kept.write_text(str(self.server.server_port))
            threading.Thread(target=self.server.serve_forever, daemon=True, name='IASC-stars').start()
        return f'127.0.0.1:{self.server.server_port}'

    def stop(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def clear(self):
        """Forget the kept fields: they are needed only while a set is worked on."""
        self.known = []
        for file in (*self.folder.glob('*.html'), *self.folder.glob('*.txt')):
            file.unlink(missing_ok=True)
