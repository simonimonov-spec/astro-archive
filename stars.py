"""The star catalogue for Astrometrica, answered from this computer.

Astrometrica 4.10 asks VizieR only over plain http and gives up after a few seconds, while a full field takes
the servers longer. So its settings name this small server, which listens on 127.0.0.1 only. It fetches the
same question over https beforehand and keeps the answer; a second question about the field is answered at once.
"""
from __future__ import annotations
import hashlib, http.client, http.server, math, re, threading, time, urllib.parse, urllib.request
from pathlib import Path
from .site import trusted_context

ESA = 'gea.esac.esa.int'
SOURCES = ('vizier.cfa.harvard.edu', 'vizier.cds.unistra.fr', ESA)  # two of VizieR, then the archive that the catalogue comes from
JOBS = f'https://{ESA}/tap-server/tap/async'  # the queue of ESA; its direct way (sync) is refused whenever many ask
COLUMNS = 'ra,dec,pmra,pmdec,phot_g_mean_mag'
MOST = 40000      # stars asked for at once: ESA cuts an answer at 50 000 without a word
LONGEST = 240     # seconds for a field at ESA: 7 to 17 as a rule, 86 for 46 504 stars in the Milky Way
PATH = '/viz-bin/VizieR'
# The question as Astrometrica 4.10.6.453 asks it with the PS1 and PS2 settings of IASC (Gaia DR1). It asks for a square
# of 20.8 to 24.8 arcminutes, by the rotation of the frames; the prepared one holds them all.
QUESTION = (PATH + '?-out.max=unlimited&-out.form=ascii%20table&-c={place}&-c.eq=J2000&-c.geom=b&-c.r=25.0&-c.u=arcmin'
            '&-out=RA_ICRS&-out=DE_ICRS&-out=pmRA&-out=pmDE&-out=<Gmag>&<Gmag>=<25.1&-source=I/337/')
FEWEST = 30       # fewer faint stars than this in 24 arcminutes means a mirror without the whole catalogue
PART = 16384      # bytes: a megabyte written to this computer at once stalls in Windows before its end, three times out of four
NEAR = 1 / 60     # degrees: the frames of one set are never exactly on one another
# A star of magnitude 14 or fainter. The brighter ones come also from the small Tycho tables of I/337, which the mirrors in
# South Africa and China answer with while their main table is empty: 88 rows near the Milky Way, none fainter than 13.
_FAINT = re.compile(rb'\d{2,3}\.\d{5,}[ ]+[+-]?\d{1,2}\.\d{5,}[ ][^\r\n]*[ ](?:1[4-9]|2\d)\.\d+[ ]*(?=[\r\n]|$)')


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


_REST = _split(question(0, 0))[3]


def _from_esa(get, ra, dec, size):
    """The same stars (Gaia DR1) from the archive of ESA, in the table that VizieR would write."""
    half, end = size / 120, time.monotonic() + LONGEST

    def ask(low, high):
        job, _ = get(JOBS, urllib.parse.urlencode(dict(REQUEST='doQuery', LANG='ADQL', FORMAT='csv', PHASE='RUN', QUERY=(
            f"SELECT TOP {MOST} {COLUMNS} FROM gaiadr1.gaia_source WHERE phot_g_mean_mag<25.1 AND dec>={low:.6f} AND dec<{high:.6f} "
            f"AND 1=CONTAINS(POINT('ICRS',ra,dec),CIRCLE('ICRS',{ra:.6f},{dec:.6f},{half * 1.5:.6f}))"))).encode())
        while (phase := get(job + '/phase')[1].strip()) != b'COMPLETED':
            if phase not in (b'PENDING', b'QUEUED', b'EXECUTING') or time.monotonic() > end:
                raise OSError('ESA')
            time.sleep(1)
        head, *rows = get(job + '/results/result')[1].decode('ascii', 'replace').splitlines() or ['']
        if head != COLUMNS:  # a page about a fault
            raise OSError('ESA')
        if len(rows) < MOST:
            return rows
        middle = (low + high) / 2
        return ask(low, middle) + ask(middle, high)
    stars = (row.split(',') for row in ask(dec - half, dec + half))
    return _table(s for s in stars if abs((float(s[0]) - ra + 180) % 360 - 180) * math.cos(math.radians(dec)) <= half)


def _table(stars):
    """Stars as an „ascii table“ of VizieR: its columns, their places and decimals."""
    motion = lambda value: f'{float(value):9.3f}' if value else ' ' * 9
    rows = (f'   <A href="#"><EM>{n:2}</EM></A>  {float(ra):014.10f}  {float(dec):+014.10f}  {motion(pmra)}  {motion(pmde)}  {float(g):6.3f}\n'
            for n, (ra, dec, pmra, pmde, g) in enumerate(stars, 1))
    return ('<HTML><HEAD><TITLE>VizieR</TITLE></HEAD><BODY>\nI/337/gaia: Gaia DR1 (Gaia Collaboration, 2016), from the archive of ESA\n'
            '<PRE><HR><EM> Full</EM>      RA_ICRS         DE_ICRS        pmRA       pmDE    &lt;Gmag&gt;\n'
            '             deg             deg         mas/yr     mas/yr     mag \n<HR>\n' + ''.join(rows) + '<HR></PRE>\n</BODY></HTML>\n').encode()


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

        def get(address, data=None):
            with opener.open(urllib.request.Request(address, data, {'User-Agent': 'AstroArchive-IASC/2.0'}), timeout=45) as response:
                return response.geturl(), response.read(20_000_000)
        for host in self.sources:
            if host == ESA and where[3] != _REST:  # another catalogue than the one asked for here
                continue
            try:
                body = _from_esa(get, *where[:3]) if host == ESA else get(f'https://{host}{urllib.parse.quote(path, safe="/?&=%")}')[1]
            except (OSError, http.client.HTTPException):  # the second: cut off in the middle of the answer
                continue
            if len(_FAINT.findall(re.sub(rb'<[^>]*>', b'', body))) >= FEWEST:
                file = self.folder / (hashlib.sha256(path.encode()).hexdigest()[:20] + '.html')
                file.with_suffix('.txt').write_text(path, encoding='utf-8')
                file.write_bytes(body)
                self.known.append((*where, file))
                self.problem = ''
                return body
        self.problem = 'Звездният каталог не отговаря (Харвард, Страсбург и ESA). Опитай след малко.'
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
