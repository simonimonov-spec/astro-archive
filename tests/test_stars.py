import http.client, re, tempfile, unittest, urllib.error, urllib.parse, urllib.request
from pathlib import Path
from unittest import mock
from .support import stars

BODY = b'<PRE>' + b'\n'.join(b"<A href='x'>1</A>  065.6554935987  +17.0334655500        20.442" for _ in range(40)) + b'</PRE>'
# Recorded from Astrometrica 4.10.6.453
ASKED = ('/viz-bin/VizieR?-out.max=unlimited&-out.form=ascii%20table&-c=04%2022%2029.7%20%2b17%2013%2057&-c.eq=J2000&-c.geom=b&-c.r=24.2&-c.u=arcmin'
         '&-out=RA_ICRS&-out=DE_ICRS&-out=pmRA&-out=pmDE&-out=%3CGmag%3E&%3CGmag%3E=%3C25.1&-source=I/337/')

# The same stars on 2026-12-31 as the archive of ESA gives them and, below, as VizieR writes them. The fifth has no proper motion.
AT_ESA = """300.1927624644967,29.821602010360163,12.449322952382435,-114.14938046288304,7.660298053239753
300.2133924548145,29.845743938613545,-3.4979431102424887,-9.151372035848837,10.780341551823359
300.16611106476483,29.84209565336785,-6.097641660404124,7.866527239366973,10.926740954030269
300.0801764094687,29.82150586360758,3.3273102004393214,-1.7431489703658047,7.805445928233723
299.9576854127058,29.950395490110243,,,17.70191940958691""".splitlines()
AS_VIZIER = """    1  300.1927624645  +29.8216020104     12.449   -114.149   7.660
    2  300.2133924548  +29.8457439386     -3.498     -9.151  10.780
    3  300.1661110648  +29.8420956534     -6.098      7.867  10.927
    4  300.0801764095  +29.8215058636      3.327     -1.743   7.805
    5  299.9576854127  +29.9503954901                        17.702""".splitlines()


class Esa:
    """The archive of ESA without a network: a question becomes a job, the job is asked for until it is done."""
    def __init__(self, rows, phases=('QUEUED', 'EXECUTING', 'COMPLETED'), head='ra,dec,pmra,pmdec,phot_g_mean_mag', cut=50000):
        self.rows, self.phases, self.head, self.cut, self.asked, self.jobs = rows, phases, head, cut, [], {}

    def open(self, request, timeout):
        address = request.full_url
        self.asked.append(address)
        if request.host != 'gea.esac.esa.int':
            raise urllib.error.URLError('timed out')
        if address.endswith('/async'):
            query = dict(urllib.parse.parse_qsl(request.data.decode()))['QUERY']
            low, high = (float(re.search(sign + r'(-?[\d.]+)', query)[1]) for sign in ('dec>=', 'dec<'))
            rows = [row for row in self.rows if low <= float(row.split(',')[1]) < high]
            job = f'{address}/{len(self.jobs)}'
            self.jobs[job] = [list(self.phases), rows[:min(self.cut, int(re.search(r'TOP (\d+)', query)[1]))]]
            return self.page(job, '<job/>')
        job = self.jobs[re.match(r'.*/async/\d+', address)[0]]
        if address.endswith('/phase'):
            return self.page(address, job[0].pop(0) if len(job[0]) > 1 else job[0][0])
        return self.page(address, '\n'.join((self.head, *job[1])) + '\n')

    @staticmethod
    def page(address, text):
        page = mock.MagicMock()
        page.__enter__.return_value = page
        page.geturl.return_value, page.read.return_value = address, text.encode()
        return page


class StarTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.stars = stars.Stars(Path(self.temp.name) / 'Stars', ('first', 'second'))

    def tearDown(self):
        self.stars.stop()
        self.temp.cleanup()

    def test_place_as_astrometrica_writes_it(self):
        self.assertEqual(stars.place(65.62451256399, 17.232505361332), '04 22 29.9 +17 13 57')
        self.assertEqual(stars.place(359.99999, -0.5), '00 00 00.0 -00 30 00')
        ra, dec, *_ = stars._split(stars.question(10.5, -0.5))
        self.assertAlmostEqual(ra, 10.5, 3)
        self.assertAlmostEqual(dec, -0.5, 3)

    def test_the_question_of_astrometrica_is_answered_from_the_kept_field(self):
        with mock.patch.object(self.stars, '_fetch', wraps=lambda path: self.keep(path)) as fetch:
            self.stars.prepare(65.62451256399, 17.232505361332)
            address = self.stars.start()
            with urllib.request.urlopen(f'http://{address}{ASKED}', timeout=5) as response:
                self.assertEqual(response.read(), BODY)
            with urllib.request.urlopen(f'http://{address}{ASKED.replace("24.2", "20.8")}', timeout=5) as response:  # PS2: turned otherwise
                self.assertEqual(response.read(), BODY)
            self.assertEqual(fetch.call_count, 1)
            self.stars.prepare(70, 17)
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual(self.stars.server.server_address[0], '127.0.0.1')

    def test_a_dense_field_arrives_whole_and_at_once(self):
        address, big = self.stars.start(), BODY * 400  # 1.2 MB, as near the Milky Way
        with mock.patch.object(self.stars, 'answer', return_value=big):
            for _ in range(12):  # written at once it stalled three times out of four
                with urllib.request.urlopen(f'http://{address}{ASKED}', timeout=2) as response:
                    self.assertEqual(len(response.read()), len(big))

    def keep(self, path):
        file = self.stars.folder / 'kept.html'
        file.write_bytes(BODY)
        self.stars.known.append((*stars._split(path), file))
        return BODY

    def test_a_mirror_without_the_catalogue_is_passed_over(self):
        opener, asked = mock.Mock(), []

        def answer(request, timeout):
            asked.append(request.host)
            page = mock.MagicMock()
            page.__enter__.return_value.read.return_value = b'<PRE>065.6554935987  +17.0334655500</PRE>' if request.host == 'first' else BODY
            return page
        opener.open = answer
        with mock.patch.object(stars.urllib.request, 'build_opener', return_value=opener):
            self.stars.prepare(65, 17)
            self.assertEqual(asked, ['first', 'second'])
            self.stars.sources = ('first',)
            with self.assertRaises(ValueError):
                self.stars.prepare(80, 17)
        self.assertIn('не отговаря', self.stars.problem)
        self.assertEqual(len(stars.Stars(self.stars.folder).known), 1)

    def test_only_a_whole_catalogue_is_taken(self):
        # Seen on 2026-12-31: Harvard redirects to itself, Strasbourg has a page about the fault, and the mirrors in South
        # Africa and China answer without the main table: only the bright stars of Tycho, each of them twice.
        bright = b'<PRE>' + b'\n'.join(b"<A HREF='x'>1</A>  300.0803446416  +30.0543358955     25.546     15.161  10.638" for _ in range(88)) + b'</PRE>'
        faults = dict(stopped=urllib.error.URLError('timed out'), slow=TimeoutError('timed out'), cut=http.client.IncompleteRead(BODY[:900]), missing=urllib.error.HTTPError('x', 404, 'Not Found', {}, None),
                      loop=urllib.error.HTTPError('x', 301, 'The HTTP server returned a redirect error that would lead to an infinite loop.', {}, None),
                      page=b'<html><h1>404</h1><p>This page is currently unavailable.</p></html>' * 50, part=bright)

        def answer(request, timeout):
            asked.append(request.host)
            given = faults.get(request.host, BODY)
            if isinstance(given, Exception):
                raise given
            page = mock.MagicMock()
            page.__enter__.return_value.read.return_value = given
            return page
        with mock.patch.object(stars.urllib.request, 'build_opener', return_value=mock.Mock(open=answer)):
            for ra, fault in enumerate(faults):
                with self.subTest(fault):
                    asked, self.stars.sources = [], (fault,)
                    with self.assertRaises(ValueError):
                        self.stars.prepare(ra * 10, 17)
                    self.assertIn('не отговаря', self.stars.problem)
                    self.assertEqual(list(self.stars.folder.glob('*.html')), [])
            asked, self.stars.sources = [], (*faults, 'living', 'never')
            self.assertEqual(self.stars.answer(stars.question(200, 17)), BODY)
        self.assertEqual(asked, [*faults, 'living'])
        self.assertEqual(self.stars.problem, '')

    def from_esa(self, esa, ra=300.0, dec=30.0):
        """The lines of the table for a field while the servers of VizieR are down."""
        self.stars.sources = stars.SOURCES
        with mock.patch.object(stars.urllib.request, 'build_opener', return_value=esa), mock.patch.object(stars.time, 'sleep'):
            body = self.stars.answer(stars.question(ra, dec))
        return re.sub(r'<[^>]*>', '', body.decode()).splitlines()

    def test_esa_gives_the_table_as_vizier_writes_it(self):
        faint = [f'{299.9 + i / 1000},30.01,,,18.5' for i in range(40)]
        far = ['299.6,30.0,,,18.5', '300.4,30.0,,,18.5']  # beside the square of 25 arcminutes
        esa = Esa([*AT_ESA, *far, *faint])
        lines = self.from_esa(esa)
        begin = lines.index(AS_VIZIER[0])
        self.assertEqual(lines[begin:begin + 5], AS_VIZIER)
        self.assertEqual(sum(bool(re.match(r' *\d+  \d{3}\.\d{10}  [+-]', line)) for line in lines), 45)
        self.assertEqual([a.split('/')[2] for a in esa.asked[:3]], list(stars.SOURCES))  # VizieR first
        self.assertEqual(self.stars.problem, '')
        asked = len(esa.asked)
        self.from_esa(esa)
        self.assertEqual(len(esa.asked), asked)  # kept

    def test_a_field_over_the_start_of_right_ascension(self):
        lines = self.from_esa(Esa([f'{(359.9 + i / 200) % 360},-0.1,,,18.5' for i in range(40)]), 0.0, 0.0)
        self.assertEqual(sum('-00.1000000000' in line for line in lines), 40)

    def test_a_crowded_field_is_asked_in_parts_and_no_star_is_lost(self):
        rows = [f'{299.9 + i / 5000},{29.8 + i / 2500},,,18.5' for i in range(1000)]
        esa = Esa(rows, cut=300)  # it cuts without a word
        with mock.patch.object(stars, 'MOST', 200):
            lines = self.from_esa(esa)
        found = [line.split()[2] for line in lines if line.endswith('18.500')]
        self.assertEqual(sorted(found), sorted(f'+{29.8 + i / 2500:.10f}' for i in range(1000)))

    def test_esa_out_of_order_is_not_taken_for_a_catalogue(self):
        rows = [f'{299.9 + i / 1000},30.01,,,18.5' for i in range(40)]
        for fault, esa in dict(failed=Esa(rows, ('EXECUTING', 'ERROR')), endless=Esa(rows, ('QUEUED',)), page=Esa(rows, head='<html>'), empty=Esa([])).items():
            with self.subTest(fault), mock.patch.object(stars, 'LONGEST', .05):
                with self.assertRaises(ValueError):
                    self.from_esa(esa)
                self.assertIn('ESA', self.stars.problem)
                self.assertEqual(list(self.stars.folder.glob('*.html')), [])

    def test_esa_is_asked_only_for_the_catalogue_it_replaces(self):
        esa, self.stars.sources = Esa(AT_ESA * 10), stars.SOURCES
        with mock.patch.object(stars.urllib.request, 'build_opener', return_value=esa), self.assertRaises(ValueError):
            self.stars.answer(ASKED.replace('I/337/', 'I/322A/'))
        self.assertFalse(any('esa.int' in address for address in esa.asked))

    def test_other_questions_are_refused(self):
        for path in ('/', '/viz-bin/VizieR?-source=x', '/other?-c=04%2022%2029.7%20%2b17%2013%2057'):
            with self.assertRaises(ValueError):
                self.stars.answer(path)
