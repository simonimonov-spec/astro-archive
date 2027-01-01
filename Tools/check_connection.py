"""The HTTPS of the program: Windows judges the certificates, also those that Python does not see.

    python Tools/check_connection.py [refuse] [github]

refuse: a false server on this computer must be turned away, no network. github: needs the internet."""
from __future__ import annotations
import datetime
import http.server
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Backend.Tools import solver  # noqa: E402
from Core.plugins import downloads  # noqa: E402

failures = []


def check(name, condition, detail=''):
    print(('OK   ' if condition else 'FAIL ') + name + ('' if condition else f'  ({detail})'), flush=True)
    if not condition:
        failures.append(name)


def outcome(call, *args):
    try:
        return len(call(*args)), ''
    except (OSError, ValueError) as error:
        return 0, str(error)


def refuse():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'localhost')])
    made = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(1)).not_valid_after(now + datetime.timedelta(1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]), False).sign(key, hashes.SHA256()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / 'false.pem'
        file.write_bytes(made.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        context.load_cert_chain(file)

    asked = []

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    class Server(http.server.ThreadingHTTPServer):
        def handle_error(self, request, client_address):  # the client hangs up, as it should
            pass

    with Server(('127.0.0.1', 0), Page) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        address = f'https://localhost:{server.server_port}/'
        for who, fetch in (('плъгините', lambda: downloads.fetch(address, 1000)), ('каталозите', lambda: solver.fetch(address))):
            size, problem = outcome(fetch)
            check(f'фалшив сървър: {who} го отказват', 'CERTIFICATE' in problem.upper() and not asked, problem or size)
        server.shutdown()


def github():
    seen = ssl.enum_certificates
    ssl.enum_certificates = lambda store: []  # a Windows that has not fetched the root certificate yet
    try:
        for who, fetch in (('плъгините', lambda: downloads.fetch(downloads.CATALOG_URL, 300_000)), ('каталозите', lambda: solver.fetch(downloads.CATALOG_URL))):
            size, problem = outcome(fetch)
            check(f'коренът го няма в списъка на Python: {who} се теглят', size > 1000, problem)
    finally:
        ssl.enum_certificates = seen
    from Backend.Foundation.connection import trusted_context
    host = 'raw.githubusercontent.com'
    with socket.create_connection((host, 443), timeout=12) as plain:
        try:
            trusted_context().wrap_socket(plain, server_hostname='example.org').close()
            check('истински сертификат на друг сайт се отказва', False, 'приет')
        except ssl.SSLCertVerificationError:
            check('истински сертификат на друг сайт се отказва', True)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    for part in sys.argv[1:] or ('refuse', 'github'):
        {'refuse': refuse, 'github': github}[part]()
    print('ГРЕШКИ: ' + ', '.join(failures) if failures else 'Всичко е наред.')
    sys.exit(bool(failures))
