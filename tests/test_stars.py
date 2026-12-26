import tempfile, unittest, urllib.parse, urllib.request
from pathlib import Path
from unittest import mock
from .support import stars

BODY = b'<PRE>' + b'\n'.join(b"<A href='x'>1</A>  065.6554935987  +17.0334655500        20.442" for _ in range(40)) + b'</PRE>'
# Recorded from Astrometrica 4.10.6.453
ASKED = ('/viz-bin/VizieR?-out.max=unlimited&-out.form=ascii%20table&-c=04%2022%2029.7%20%2b17%2013%2057&-c.eq=J2000&-c.geom=b&-c.r=24.2&-c.u=arcmin'
         '&-out=RA_ICRS&-out=DE_ICRS&-out=pmRA&-out=pmDE&-out=%3CGmag%3E&%3CGmag%3E=%3C25.1&-source=I/337/')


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

    def test_other_questions_are_refused(self):
        for path in ('/', '/viz-bin/VizieR?-source=x', '/other?-c=04%2022%2029.7%20%2b17%2013%2057'):
            with self.assertRaises(ValueError):
                self.stars.answer(path)
