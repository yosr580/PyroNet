"""HTTP and WebSocket server, Python standard library only (asyncio).

Serves the dashboard's files and upgrades /ws to a WebSocket (RFC 6455). Kept small on purpose:
the ESP32 firmware does the same with esp_http_server (static files from flash + httpd_ws).
"""
import asyncio, base64, hashlib, mimetypes, os, struct
from urllib.parse import parse_qs, unquote, urlsplit

WS_GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
MAX_MSG = 64 * 1024          # a screen never sends more than this in one message
TYPES = {'.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.html': 'text/html; charset=utf-8',
         '.json': 'application/json', '.svg': 'image/svg+xml', '.jpg': 'image/jpeg', '.png': 'image/png',
         '.woff2': 'font/woff2', '.webmanifest': 'application/manifest+json'}


class WebSocket:
    def __init__(self, reader, writer, peer):
        self.r, self.w, self.peer = reader, writer, peer
        self.closed = False
        self._lock = asyncio.Lock()

    async def send(self, text):
        if self.closed:
            return
        data = text.encode('utf-8')
        n = len(data)
        head = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack('>H', n) if n < 65536 else bytes([127]) + struct.pack('>Q', n))
        try:
            async with self._lock:
                self.w.write(head + data)
                await self.w.drain()
        except (ConnectionError, OSError):
            self.closed = True

    async def _frame(self):
        b1, b2 = await self.r.readexactly(2)
        op, masked, n = b1 & 0x0F, b2 & 0x80, b2 & 0x7F
        if n == 126:
            n = struct.unpack('>H', await self.r.readexactly(2))[0]
        elif n == 127:
            n = struct.unpack('>Q', await self.r.readexactly(8))[0]
        if n > MAX_MSG or not masked:          # browsers always mask; anything else is not a screen
            raise ConnectionError('bad frame')
        mask = await self.r.readexactly(4)
        data = bytearray(await self.r.readexactly(n))
        for i in range(n):
            data[i] ^= mask[i & 3]
        return bool(b1 & 0x80), op, bytes(data)

    async def recv(self):
        """Next text message, or None when the connection ends."""
        buf, kind = b'', None
        try:
            while True:
                fin, op, data = await self._frame()
                if op == 0x8:                                   # close
                    await self._control(0x8, data[:2])
                    return None
                if op == 0x9:                                   # ping
                    await self._control(0xA, data)
                    continue
                if op == 0xA:
                    continue
                if op in (0x1, 0x2):
                    kind, buf = op, data
                elif op == 0x0 and kind:
                    buf += data
                else:
                    return None
                if len(buf) > MAX_MSG:
                    return None
                if fin:
                    if kind == 0x1:
                        return buf.decode('utf-8', 'replace')
                    buf, kind = b'', None                       # binary: ignored
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            return None

    async def _control(self, op, data):
        try:
            async with self._lock:
                self.w.write(bytes([0x80 | op, len(data)]) + data)
                await self.w.drain()
        except (ConnectionError, OSError):
            self.closed = True

    def close(self):
        self.closed = True
        try:
            self.w.close()
        except Exception:
            pass


async def http_reply(writer, code, reason, body=b'', ctype='text/plain; charset=utf-8', extra=''):
    head = ('HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\nCache-Control: no-cache\r\n'
            'X-Content-Type-Options: nosniff\r\nConnection: close\r\n%s\r\n') % (code, reason, ctype, len(body), extra)
    writer.write(head.encode('latin-1') + body)
    try:
        await writer.drain()
    except (ConnectionError, OSError):
        pass
    writer.close()


def make_handler(web_root, on_socket, log=print, routes=None):
    """routes: optional async (method, path, query, headers, writer) -> True when it answered (camera images)."""
    root = os.path.realpath(web_root)

    async def handle(reader, writer):
        peer = writer.get_extra_info('peername')
        try:
            line = await asyncio.wait_for(reader.readline(), 10)
            headers = {}
            while True:
                h = await asyncio.wait_for(reader.readline(), 10)
                if h in (b'\r\n', b'\n', b''):
                    break
                k, _, v = h.decode('latin-1').partition(':')
                headers[k.strip().lower()] = v.strip()
                if len(headers) > 64:
                    raise ValueError
            method, target, _ = line.decode('latin-1').split(' ', 2)
        except (ValueError, asyncio.TimeoutError, ConnectionError, OSError):
            writer.close()
            return
        path = unquote(urlsplit(target).path)

        if path == '/ws':
            key = headers.get('sec-websocket-key')
            if headers.get('upgrade', '').lower() != 'websocket' or not key:
                await http_reply(writer, 400, 'Bad Request', b'WebSocket only')
                return
            # a page from another site cannot drive the node from a visitor's browser
            origin = headers.get('origin')
            if origin and urlsplit(origin).netloc != headers.get('host'):
                await http_reply(writer, 403, 'Forbidden', b'origin')
                return
            accept = base64.b64encode(hashlib.sha1(key.encode() + WS_GUID).digest()).decode()
            writer.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          'Sec-WebSocket-Accept: %s\r\n\r\n' % accept).encode())
            await writer.drain()
            ws = WebSocket(reader, writer, peer)
            try:
                await on_socket(ws)
            finally:
                ws.close()
            return

        if method not in ('GET', 'HEAD'):
            await http_reply(writer, 405, 'Method Not Allowed')
            return
        if routes:
            q = {k: v[0] for k, v in parse_qs(urlsplit(target).query).items()}
            if await routes(method, path, q, headers, writer):
                return
        if path.endswith('/'):
            path += 'index.html'
        full = os.path.realpath(os.path.join(root, path.lstrip('/')))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            await http_reply(writer, 404, 'Not Found', b'not found')
            return
        ext = os.path.splitext(full)[1].lower()
        with open(full, 'rb') as f:
            body = f.read()
        ctype = TYPES.get(ext) or mimetypes.guess_type(full)[0] or 'application/octet-stream'
        await http_reply(writer, 200, 'OK', b'' if method == 'HEAD' else body, ctype)

    return handle
