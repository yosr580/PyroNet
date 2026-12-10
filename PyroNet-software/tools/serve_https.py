"""Serve the Watchtower dashboard over HTTPS on the local network.

Why: browsers only allow system notifications, the service worker (needed for notifications on
Android), the clipboard and GPS on HTTPS pages (or on localhost). Over plain http://192.168.x.x
a phone shows the siren and the in-page alerts, but never a system notification.

How: on the first run this script creates, in C:/sight/certs (outside the web folder):
  - a small certificate authority, "Watchtower local CA", valid 10 years,
    restricted (name constraints) to localhost and private network addresses,
  - a server certificate signed by it, for this PC's local addresses, valid 397 days.
Each phone installs the CA certificate once (instructions on the setup page). After that the
dashboard opens at https://<pc-address>:8443/ with no warning, and notifications work.
If the PC's address changes, the server certificate is made again; the phones keep trusting it.

Keep certs/ca.key private: whoever has it can make certificates the phones trust (for local
addresses only, thanks to the name constraints). The central node (ESP32) can use a server
certificate signed by the same CA, so the phones trust it too (see README).

Usage (from C:\\sight):
  python tools/serve_https.py                 HTTPS on 8443, setup page on http://<pc>:8080/
  python tools/serve_https.py --port 9443 --setup-port 0      other port, no setup page
"""
import argparse, datetime, http.server, ipaddress, os, socket, ssl, sys, threading
from functools import partial

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, 'watchtower')
CERTS = os.path.join(ROOT, 'certs')

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
except ImportError:
    sys.exit('This script needs the "cryptography" package: python -m pip install cryptography')

PRIVATE_NETS = ['10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '127.0.0.0/8', '169.254.0.0/16']


def local_ips():
    """IPv4 addresses of this PC, plus the Windows hotspot address."""
    ips = {'127.0.0.1', '192.168.137.1'}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # the address used to reach the outside, without sending anything
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(('10.255.255.255', 1)); ips.add(s.getsockname()[0]); s.close()
    except OSError:
        pass
    return sorted(ip for ip in ips if any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in PRIVATE_NETS))


def save(path, data, private=False):
    with open(path, 'wb') as f:
        f.write(data)
    if private:
        try: os.chmod(path, 0o600)
        except OSError: pass


def make_ca():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Watchtower local CA (%s)' % socket.gethostname()),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, 'PyroNet Watchtower')])
    now = datetime.datetime.now(datetime.timezone.utc)
    permitted = [x509.DNSName('localhost')] + [x509.IPAddress(ipaddress.ip_network(n)) for n in PRIVATE_NETS]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False, key_agreement=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            # only local names and private addresses: even if ca.key leaked, it could not impersonate a real website
            .add_extension(x509.NameConstraints(permitted_subtrees=permitted, excluded_subtrees=None), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    save(os.path.join(CERTS, 'ca.key'), key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                         serialization.NoEncryption()), private=True)
    save(os.path.join(CERTS, 'ca.crt'), cert.public_bytes(serialization.Encoding.PEM))
    print('Created a new local certificate authority in', CERTS)


def make_server(ips):
    ca_key = serialization.load_pem_private_key(open(os.path.join(CERTS, 'ca.key'), 'rb').read(), None)
    ca = x509.load_pem_x509_certificate(open(os.path.join(CERTS, 'ca.crt'), 'rb').read())
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    san = [x509.DNSName('localhost')] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Watchtower ' + (ips[-1] if ips else 'localhost'))]))
            .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=397))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=False, content_commitment=False, data_encipherment=False,
                                         key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    save(os.path.join(CERTS, 'server.key'), key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                             serialization.NoEncryption()), private=True)
    # the chain (server + CA) so clients that do not have the CA yet still see who signed it
    save(os.path.join(CERTS, 'server.crt'), cert.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM))
    print('Created a server certificate for:', ', '.join(['localhost'] + ips))


def server_cert_ok(ips):
    """The server certificate exists, covers every current address, and has more than 30 days left."""
    path = os.path.join(CERTS, 'server.crt')
    if not os.path.exists(path):
        return False
    cert = x509.load_pem_x509_certificate(open(path, 'rb').read())
    have = {str(ip) for ip in cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)}
    end = getattr(cert, 'not_valid_after_utc', None) or cert.not_valid_after.replace(tzinfo=datetime.timezone.utc)
    return set(ips) <= have and end - datetime.datetime.now(datetime.timezone.utc) > datetime.timedelta(days=30)


def ensure_certs():
    os.makedirs(CERTS, exist_ok=True)
    if not (os.path.exists(os.path.join(CERTS, 'ca.key')) and os.path.exists(os.path.join(CERTS, 'ca.crt'))):
        make_ca()
    ips = local_ips()
    if not server_cert_ok(ips):
        make_server(ips)
    return ips


class Quiet(http.server.SimpleHTTPRequestHandler):
    timeout = 30  # an idle kept-alive connection is closed after 30 s
    def log_message(self, fmt, *args):  # pages asked for, so a phone's visits show up in the log
        if args and isinstance(args[0], str) and args[0].startswith('GET'):
            log('%s  %s  %s' % (self.address_string(), args[0].split(' ')[1], args[1]))

    def end_headers(self):
        # the live data must never come from a cache
        if self.path.split('?')[0].endswith('.json'):
            self.send_header('Cache-Control', 'no-store')
        super().end_headers()


SETUP = """<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Watchtower · HTTPS</title><style>
body{{margin:0;font:16px/1.55 system-ui,sans-serif;background:#0b0d14;color:#eef0f5;padding:24px 16px}}main{{max-width:560px;margin:auto}}
h1{{font-size:22px;font-weight:500}}h2{{font-size:15px;font-weight:600;margin:28px 0 6px}}a{{color:#eef0f5}}
.btn{{display:inline-block;padding:12px 18px;border-radius:12px;background:#eef0f5;color:#0b0d14;text-decoration:none;font-weight:500;margin:6px 0}}
ol{{padding-left:20px}}li{{margin:6px 0}}code{{background:#1a1e2a;padding:2px 6px;border-radius:6px}}small,.m{{color:#a3a9b8}}
</style></head><body><main>
<h1>Watchtower en HTTPS</h1>
<p class="m">Une seule fois par téléphone : installer le certificat local, puis ouvrir l'adresse HTTPS. Les notifications système marchent alors.<br>
<small>Once per phone: install the local certificate, then open the HTTPS address. System notifications then work.</small></p>
<h2>1. Télécharger le certificat</h2>
<a class="btn" href="/watchtower-ca.crt">Télécharger watchtower-ca.crt</a>
<h2>2. L'installer</h2>
<ol><li><b>Android</b> : Paramètres → Sécurité → Plus de paramètres de sécurité → Chiffrement et identifiants → Installer un certificat → <b>Certificat CA</b> → choisir <code>watchtower-ca.crt</code> dans Téléchargements. (Le chemin varie un peu selon le téléphone : cherchez « certificat CA » dans les Paramètres.)</li>
<li><b>iPhone</b> : ouvrir le fichier dans Safari → Réglages → Profil téléchargé → Installer. Puis Réglages → Général → Informations → Réglages des certificats → activer « Watchtower local CA ». Les notifications demandent d'ajouter la page à l'écran d'accueil (Partager → Sur l'écran d'accueil), iOS 16.4 ou plus.</li></ol>
<h2>3. Ouvrir le tableau de bord</h2>
{links}
<p class="m"><small>Empreinte SHA-256 du certificat (pour vérifier) :<br><code style="word-break:break-all">{fp}</code></small></p>
</main></body></html>"""


class Setup(http.server.BaseHTTPRequestHandler):
    """Plain HTTP: the setup page and the CA certificate; anything else goes to the HTTPS address."""
    https_port = 8443
    links = ''
    fp = ''

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        path = self.path.split('?')[0]
        if path == '/watchtower-ca.crt':
            data = open(os.path.join(CERTS, 'ca.crt'), 'rb').read()
            self.send_response(200)
            self.send_header('Content-Type', 'application/x-x509-ca-cert')
            self.send_header('Content-Disposition', 'attachment; filename="watchtower-ca.crt"')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data)
        elif path in ('/', '/setup'):
            data = SETUP.format(links=self.links, fp=self.fp).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data)
        else:
            host = (self.headers.get('Host') or 'localhost').split(':')[0]
            self.send_response(302)
            self.send_header('Location', 'https://%s:%d%s' % (host, self.https_port, self.path))
            self.end_headers()

    do_HEAD = do_GET


LOG = os.path.join(ROOT, 'serve_https.log')
_seen = {}


def log(line):
    """Connection log, in C:/sight/serve_https.log and on screen; the same line at most once a minute."""
    now = datetime.datetime.now()
    if (now - _seen.get(line, datetime.datetime.min)).total_seconds() < 60:
        return
    _seen[line] = now
    line = now.strftime('%H:%M:%S  ') + line
    print(line)
    try:
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except OSError:
        pass


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 64   # phones open several connections at once
    daemon_threads = True


class TLSServer(Server):
    """HTTPS where each TLS handshake happens in the connection's own thread, with a time limit.
    Wrapping the listening socket instead does the handshake inside accept(): one phone that
    connects and then waits (on a certificate warning, say) blocks the server, the queue fills
    and every other connection is refused."""
    ctx = None

    def finish_request(self, request, client_address):
        request.settimeout(20)
        # Safari and others use http:// when the address is typed without https://: a TLS
        # connection starts with byte 0x16, anything else gets a redirect to the https:// address
        try:
            first = request.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        if first and first != b'\x16':
            self.redirect_plain(request, client_address)
            return
        try:
            tls = self.ctx.wrap_socket(request, server_side=True)
        except (ssl.SSLError, OSError) as e:
            # certificate not trusted yet, client gone, or not TLS at all: say who and why
            log('%s  TLS refused: %s' % (client_address[0], getattr(e, 'reason', None) or e))
            return
        log('%s  TLS ok (%s)' % (client_address[0], tls.version()))
        try:
            self.RequestHandlerClass(tls, client_address, self)
        except OSError:
            pass
        finally:
            try: tls.close()
            except OSError: pass

    def redirect_plain(self, request, client_address):
        try:
            head = b''
            while b'\r\n\r\n' not in head and len(head) < 8192:
                chunk = request.recv(2048)
                if not chunk:
                    break
                head += chunk
            lines = head.decode('latin-1').split('\r\n')
            path = lines[0].split(' ')[1] if len(lines[0].split(' ')) > 1 else '/'
            host = next((l.split(':', 1)[1].strip() for l in lines[1:] if l.lower().startswith('host:')), 'localhost')
            url = 'https://%s%s' % (host, path if path.startswith('/') else '/')
            request.sendall(('HTTP/1.1 301 Moved Permanently\r\nLocation: %s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n' % url).encode('latin-1'))
            log('%s  http:// on the HTTPS port, sent to %s' % (client_address[0], url))
        except OSError:
            pass
        finally:
            try: request.close()
            except OSError: pass


def bind(host, port, handler, what, cls=Server):
    """Listen on port, or on the next free one when another program already uses it (Oracle uses 8080, for one)."""
    for p in range(port, port + 20):
        try:
            srv = cls((host, p), handler)
        except OSError:
            continue
        if p != port:
            print('Port %d is used by another program: %s on port %d instead.' % (port, what, p))
        return srv, p
    sys.exit('No free port from %d to %d for %s.' % (port, port + 19, what))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--port', type=int, default=8443, help='HTTPS port (default 8443)')
    ap.add_argument('--setup-port', type=int, default=8080, help='plain HTTP port for the setup page, 0 for none (default 8080)')
    ap.add_argument('--host', default='0.0.0.0', help='address to listen on (default: all, so phones can connect)')
    args = ap.parse_args()
    try: sys.stdout.reconfigure(line_buffering=True)  # show the addresses at once, even when not in a console
    except AttributeError: pass

    ips = ensure_certs()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(os.path.join(CERTS, 'server.crt'), os.path.join(CERTS, 'server.key'))

    TLSServer.ctx = ctx
    httpd, args.port = bind(args.host, args.port, partial(Quiet, directory=WEB), 'HTTPS', TLSServer)

    shown = [ip for ip in ips if ip != '127.0.0.1']
    urls = ['https://%s:%d/?demo' % (ip, args.port) for ip in shown] + ['https://localhost:%d/?demo' % args.port]
    if args.setup_port:
        ca = x509.load_pem_x509_certificate(open(os.path.join(CERTS, 'ca.crt'), 'rb').read())
        Setup.https_port = args.port
        Setup.fp = ca.fingerprint(hashes.SHA256()).hex(':').upper()
        Setup.links = '<ol>' + ''.join('<li><a href="%s">%s</a></li>' % (u, u) for u in urls) + '</ol>'
        setup, args.setup_port = bind(args.host, args.setup_port, Setup, 'the setup page')
        threading.Thread(target=setup.serve_forever, daemon=True).start()

    print('\nWatchtower over HTTPS, serving', WEB)
    for u in urls:
        print('  ' + u)
    if args.setup_port:
        print('\nFirst time on a phone: open the setup page and install the certificate:')
        for ip in shown:
            print('  http://%s:%d/' % (ip, args.setup_port))
    print('\nCtrl+C to stop.')
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')


if __name__ == '__main__':
    main()
