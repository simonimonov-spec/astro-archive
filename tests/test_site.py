import ssl, unittest, unittest.mock
from datetime import date
from .support import Site, package, site


class SiteTests(unittest.TestCase):
    def test_pages_are_read(self):
        client = Site({'ps1-1_XY37_p11': (package(), False), 'ps1-2_XY40_p00': (package(), True)}, date(2027, 1, 4), date(2027, 1, 28))
        self.assertEqual(client.campaigns(), [dict(id='77', name='All Bulgaria Asteroid Search Campaign')])
        self.assertEqual(client.schedule(), [dict(name='All Bulgaria Asteroid Search Campaign', start='2027-01-04', end='2027-01-28')])
        found = client.campaign('77')
        self.assertEqual(found['period'], dict(start='2027-01-04', end='2027-01-28'))
        self.assertEqual([t['name'] for t in found['teams']], ['Star Team', 'Other'])
        page = client.team('77', '5')
        self.assertEqual([(s['name'], s['reported']) for s in page['sets']], [('ps1-1_XY37_p11', False), ('ps1-2_XY40_p00', True)])
        self.assertTrue(page['config'].endswith('PS1.cfg'))

    def test_unknown_or_locked_pages_are_told_apart(self):
        with self.assertRaises(site.LayoutChanged):
            site.image_sets('<table><tr><th>Something</th></tr></table>')
        with self.assertRaises(site.LoginRequired):
            site.image_sets('<form><input type="password"></form>')
        with self.assertRaises(site.LayoutChanged):
            site.campaigns('<h1>Maintenance</h1>')
        self.assertIsNone(site.marked(dict(marks=['fa-question'], words=['pending'])))

    def test_only_the_site_of_iasc_over_https(self):
        for url in ('http://iasc.cosmosearch.org/x', 'https://example.org/x', 'https://iasc.cosmosearch.org.example.org/', 'https://a@iasc.cosmosearch.org/', 'https://iasc.cosmosearch.org:8443/'):
            with self.assertRaises(ValueError):
                site.checked_url(url)
        self.assertEqual(site.team_page('77', '5'), 'https://iasc.cosmosearch.org/Home/ViewTeam?ID=5%2077')

    def test_windows_judges_the_certificates_and_older_programs_still_check_them(self):
        import truststore
        self.assertIs(type(site.trusted_context()), truststore.SSLContext)
        with unittest.mock.patch.dict('sys.modules', truststore=None):
            context = site.trusted_context()
        self.assertIs(type(context), ssl.SSLContext)
        self.assertTrue(context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED and context.get_ca_certs())

    def test_only_the_cookie_of_a_user_means_signed_in(self):
        client = site.Client([dict(name='__RequestVerificationToken', value='x'), dict(name='ASP.NET_SessionId', value='x')])
        self.assertFalse(client.signed())
        client.sign_in([dict(name='.AspNet.ApplicationCookie', value='x')])
        self.assertTrue(client.signed())
