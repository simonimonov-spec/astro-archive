"""The IASC site: what its pages say, and a client that never leaves its HTTPS address.

The markup of the team page (Image Set Name, Downloaded, Report Submitted, ZIP links, &check;) was seen
signed in on 2026-11-05. When a page is not recognised, LayoutChanged is raised and nothing saved is lost.
"""
from __future__ import annotations
import http.cookiejar, os, re, ssl, threading, urllib.parse, urllib.request
from datetime import date
from html.parser import HTMLParser

HOST = 'iasc.cosmosearch.org'
ORIGIN = 'https://' + HOST
MONTHS = {name: i for i, name in enumerate(('january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september',
                                            'october', 'november', 'december'), 1)}


class LoginRequired(ValueError):
    pass


class LayoutChanged(ValueError):
    pass


def trusted_context():
    """Windows judges the certificates. Older programs have no truststore: there only the roots of Windows are taken,
    because its store also keeps old intermediate certificates."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        pass
    if os.name != 'nt':
        return ssl.create_default_context()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    for cert, encoding, trust in ssl.enum_certificates('ROOT'):
        if encoding == 'x509_asn' and (trust is True or ssl.Purpose.SERVER_AUTH.oid in trust):
            context.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(cert))
    return context


def checked_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != 'https' or parts.hostname != HOST or parts.port not in (None, 443) or parts.username or parts.password:
        raise ValueError('Разрешени са само връзки към сайта на IASC.')
    return url


def signed_in(name):
    """The cookie that means a user; the site also gives others to everybody."""
    return bool(re.search(r'applicationcookie|^\.aspxauth$', name, re.I))


def team_page(campaign, team):
    return f'{ORIGIN}/Home/ViewTeam?ID={int(team)}%20{int(campaign)}'


class Page(HTMLParser):
    """The tables, links and words of a page."""
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.tables, self.links, self.words, self.login = [], [], [], False
        self.row = self.cell = self.link = None
        self.feed(source)
        self.text = ' '.join(' '.join(self.words).split())

    def handle_starttag(self, tag, attrs):
        a = {k: v or '' for k, v in attrs}
        if tag == 'input' and a.get('type', '').lower() == 'password':
            self.login = True
        elif tag == 'table':
            self.tables.append([])
        elif tag == 'tr' and self.tables:
            self.row = dict(id=a.get('id', ''), cells=[])
            self.tables[-1].append(self.row)
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = dict(id=a.get('id', ''), words=[], links=[], marks=[])
            self.row['cells'].append(self.cell)
        elif tag == 'a' and a.get('href'):
            self.link = dict(url=urllib.parse.urljoin(ORIGIN + '/', a['href'].replace('\\', '/')), words=[])
            self.links.append(self.link)
            if self.cell is not None:
                self.cell['links'].append(self.link['url'])
        if self.cell is not None:
            self.cell['marks'] += [a.get(k, '') for k in ('class', 'title', 'alt', 'aria-label')]

    def handle_data(self, data):
        self.words.append(data)
        for place in (self.cell, self.link):
            if place is not None:
                place['words'].append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th'):
            self.cell = None
        elif tag == 'tr':
            self.row = None
        elif tag == 'a':
            self.link = None


def words(place):
    return ' '.join(''.join(place['words']).split())


def same(name):
    """Names are compared without case and extra spaces."""
    return ' '.join(str(name).split()).casefold()


def campaigns(source):
    """The campaigns under way. An empty list is a normal answer between two campaigns."""
    page = Page(source)
    if not any('campaign name' in ' '.join(words(c).lower() for c in r['cells']) for t in page.tables for r in t):
        raise LayoutChanged('Списъкът с кампании в сайта не е разпознат.')
    return [dict(id=r['id'], name=words(r['cells'][0])) for t in page.tables for r in t if re.fullmatch(r'\d+', r['id']) and len(r['cells']) >= 2]


def teams(source, campaign):
    page = Page(source)
    if page.login:
        raise LoginRequired('IASC иска вход за тази кампания.')
    rows = [dict(id=r['id'].split()[0], name=words(r['cells'][0]), country=words(r['cells'][1]))
            for t in page.tables for r in t if re.fullmatch(r'\d+\s+' + re.escape(campaign), r['id']) and len(r['cells']) >= 2]
    if not rows and not any('team name' in ' '.join(words(c).lower() for c in r['cells']) for t in page.tables for r in t):
        raise LayoutChanged('Списъкът с екипи в сайта не е разпознат.')
    return rows


def day(value):
    match = re.fullmatch(r'\w+day,\s+([A-Za-z]+)\s+(\d{1,2}),\s+(\d{4})', value.strip())
    try:
        return date(int(match[3]), MONTHS[match[1].casefold()], int(match[2])).isoformat()
    except (TypeError, KeyError, ValueError):
        raise LayoutChanged('Дата в календара на IASC не е разпозната.') from None


def schedule(source):
    """The announced campaigns: name, first and last day."""
    result, seen = [], False
    for table in Page(source).tables:
        for row in table:
            cells = [words(c) for c in row['cells'][:3]]
            if [c.casefold() for c in cells] == ['start date', 'end date', 'campaign name']:
                seen = True
            elif seen and len(cells) == 3 and cells[2]:
                result.append(dict(name=cells[2], start=day(cells[0]), end=day(cells[1])))
        if seen:
            return result
    raise LayoutChanged('Календарът на IASC не е разпознат.')


def period(source):
    """The days of a campaign as written on its own page: „Monday, January 4, 2027 through …“."""
    one = r'\w+day,\s+[A-Za-z]+\s+\d{1,2},\s+\d{4}'
    match = re.search(f'({one})\\s+through\\s+({one})', Page(source).text)
    return dict(start=day(match[1]), end=day(match[2])) if match else None


def marked(cell):
    """True, False, or None when the sign in a cell is not known."""
    value = (' '.join(cell['marks']) + ' ' + words(cell)).lower()
    if re.search(r'[✓✔☑]|fa-check|glyphicon-ok|\byes\b|\btrue\b', value):
        return True
    return False if not value.strip() or re.search(r'fa-times|glyphicon-remove|\bno\b|\bfalse\b', value) else None


def image_sets(source):
    """What the page of a team offers: its sets, and the settings file of the campaign for Astrometrica."""
    page = Page(source)
    if page.login:
        raise LoginRequired('Влез в IASC, за да се видят комплектите.')
    config = next((l['url'] for l in page.links if 'configuration file' in words(l).lower()), '')
    for table in page.tables:
        head = next((r for r in table if any(re.search(r'image\s*set\s*name', words(c), re.I) for c in r['cells'])), None)
        if head is None:
            continue
        labels = [words(c).lower() for c in head['cells']]
        where = lambda text: next((i for i, label in enumerate(labels) if re.search(text, label)), None)
        name, report, result = where(r'image\s*set\s*name'), where('report'), []
        for row in table:
            cells = row['cells']
            if row is head or len(cells) <= name or not words(cells[name]) or 'no data available' in words(cells[name]).lower():
                continue
            link = next((u for c in cells for u in c['links'] if re.search(r'\.zip(?:$|\?)', u, re.I)), '')
            result.append(dict(name=words(cells[name])[:200], url=link, reported=marked(cells[report]) if report is not None and len(cells) > report else None))
        if len({same(r['name']) for r in result}) != len(result):
            raise LayoutChanged('Сайтът показва два комплекта с едно име.')
        return dict(sets=result, config=config)
    raise LayoutChanged('Таблицата с комплектите в сайта не е разпозната.')


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        checked_url(newurl)
        return super().redirect_request(request, fp, code, message, headers, newurl)


class Client:
    def __init__(self, cookies=()):
        self.jar, self.lock = http.cookiejar.CookieJar(), threading.Lock()
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=trusted_context()), urllib.request.HTTPCookieProcessor(self.jar), _Stay())
        self.sign_in(cookies)

    def sign_in(self, cookies):
        self.jar.clear()
        for c in cookies:
            self.jar.set_cookie(http.cookiejar.Cookie(0, c['name'], c['value'], None, False, HOST, False, False, '/', True, True, None, True, None, None, {}))

    def signed(self):
        return any(signed_in(c.name) for c in self.jar)

    def open(self, path, timeout=30):
        request = urllib.request.Request(checked_url(urllib.parse.urljoin(ORIGIN + '/', path)), headers={'User-Agent': 'AstroArchive-IASC/2.0'})
        with self.lock:  # one request at a time: the site is small
            response = self.opener.open(request, timeout=timeout)
        if '/account/login' in response.url.lower():
            response.close()
            raise LoginRequired('Входът в IASC липсва или е изтекъл.')
        return response

    def html(self, path):
        with self.open(path) as response:
            body = response.read(8_000_001)
        if len(body) > 8_000_000:
            raise ValueError('Страницата на IASC е прекалено голяма.')
        return body.decode('utf-8', 'replace')

    def campaigns(self):
        return campaigns(self.html('/Home/Campaigns'))

    def schedule(self):
        return schedule(self.html('/Home'))

    def campaign(self, ident):
        source = self.html(f'/Home/ViewCampaign?ID={int(ident)}')
        return dict(teams=teams(source, ident), period=period(source))

    def team(self, campaign, team):
        return image_sets(self.html(team_page(campaign, team)))
