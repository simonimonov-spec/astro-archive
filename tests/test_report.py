import unittest
from datetime import datetime
from .support import CONFIG, HEAD, mpc, report


class ReportTests(unittest.TestCase):
    def test_measurements_are_counted_by_object(self):
        text = mpc(ABC0001=4, ABC0002=2)
        self.assertEqual(report.objects(text), dict(ABC0001=4, ABC0002=2))
        self.assertEqual(report.summary(text), ('2 обекта, 6 измервания · ABC0002 има под 3 измервания', True))
        self.assertEqual(report.objects(HEAD), {})

    def test_the_line_that_astrometrica_wrote(self):  # 4.10.6.453, 2026-12-26: the extra digit of the time touches the place
        self.assertEqual(report.objects('     xxx0001  C2025 11 23.54652304 22 37.460+17 14 58.74         15.5 G      F51'), dict(xxx0001=1))

    def test_nothing_moves(self):
        text = report.nothing_found(CONFIG, 'Gaia DR1', datetime(2027, 1, 5, 21, 14, 8))
        self.assertEqual(text, HEAD + '\n     "No moving objects detected"\n\n----- end -----')
        self.assertEqual(report.summary(text), ('няма движещи се обекти', False))
        with self.assertRaises(ValueError):
            report.nothing_found(CONFIG, '')

    def test_the_catalogue_comes_from_the_log(self):
        self.assertEqual(report.net("23:44:01 - Gaia DR1: 1151 Records read (24.2' x 24.2')\n"), 'Gaia DR1')
        self.assertEqual(report.net(''), '')
