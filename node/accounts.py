"""Accounts and sessions, as the node keeps them in flash.

- Passwords: PBKDF2-HMAC-SHA256 with a per-account random salt. Never stored or sent in clear.
- Tokens: 128 random bits, valid 12 hours. Only their SHA-256 is written to disk, so a copied
  sessions file does not let anyone in.
- Wrong passwords: 5 tries per username, then 30 s refused (only that username).
"""
import hashlib, hmac, json, os, secrets, time

ITERATIONS = 120_000          # about 0.1 s on a PC; on the ESP32, as many as fit in about half a second
MAX_TRIES, LOCK_S, SESSION_H, MIN_PASS = 5, 30, 12, 8
ROLES = ['civil', 'ranger', 'municipal', 'tech', 'owner', 'admin']

# first start only: the six demo accounts (same as demo.js). Change these passwords before real use.
DEFAULTS = [
    dict(id='u1', username='sami.b', password='sami2026', name='Sami B.', role='civil'),
    dict(id='u2', username='leila.m', password='leila2026', name='Leila M.', role='ranger'),
    dict(id='u3', username='karim.h', password='karim2026', name='Karim H.', role='municipal'),
    dict(id='o1', username='hedi.t', password='hedi2026', name='Hédi T.', role='owner', phone='+21698123456', sms_lang='ar',
         contacts=[dict(id='c1', name='Mounir T.', phone='+21655432100', lang='fr')]),
    dict(id='t1', username='nour.a', password='nour2026', name='Nour A.', role='tech'),
    dict(id='a1', username='rania.k', password='rania2026', name='Rania K.', role='admin'),
]


def now():
    return int(time.time() * 1000)


def hash_password(pw, salt=None, it=ITERATIONS):
    salt = salt or secrets.token_bytes(16)
    return {'salt': salt.hex(), 'it': it, 'hash': hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), salt, it).hex()}


def check_password(rec, pw):
    h = hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), bytes.fromhex(rec['salt']), rec['it']).hex()
    return hmac.compare_digest(h, rec['hash'])


_DUMMY = hash_password('not-an-account')     # an unknown username costs the same time as a wrong password


def temp_password():
    """Easy to read out and type, no look-alike characters (l, 1, o, 0): abcd-2345-ef."""
    L, D = 'abcdefghjkmnpqrstuvwxyz', '23456789'
    p = lambda s: secrets.choice(s)
    return ''.join(p(L) for _ in range(4)) + '-' + ''.join(p(D) for _ in range(4)) + '-' + ''.join(p(L) for _ in range(2))


def token_key(tk):
    return hashlib.sha256(str(tk).encode()).hexdigest()


class Accounts:
    def __init__(self, folder):
        self.path = os.path.join(folder, 'accounts.json')
        self.spath = os.path.join(folder, 'sessions.json')
        self.tries = {}
        self.list, self.parcel_owner = [], {}
        self.sessions = {}
        self.load()

    # ---------- storage ----------
    def load(self):
        try:
            d = json.load(open(self.path, encoding='utf-8'))
            self.list, self.parcel_owner = d['accounts'], d.get('parcels', {})
        except (OSError, ValueError, KeyError):
            self.reset()
        try:
            self.sessions = json.load(open(self.spath, encoding='utf-8'))
        except (OSError, ValueError):
            self.sessions = {}

    def reset(self):
        self.list = []
        for a in DEFAULTS:
            a = json.loads(json.dumps(a))
            a['pw'] = hash_password(a.pop('password'))
            a['created'] = now()
            self.list.append(a)
        self.parcel_owner = {'P1': 'o1', 'P2': 'o1'}
        self.sessions, self.tries = {}, {}
        self.save()
        self.save_sessions()

    def save(self):
        _atomic(self.path, {'accounts': self.list, 'parcels': self.parcel_owner})

    def save_sessions(self):
        t = now()
        self.sessions = {k: v for k, v in self.sessions.items() if v['exp'] > t}
        _atomic(self.spath, self.sessions)

    # ---------- lookups ----------
    def get(self, uid):
        for a in self.list:
            if a['id'] == uid:
                return a
        return None

    def by_username(self, name):
        for a in self.list:
            if a['username'] == name:
                return a
        return None

    @staticmethod
    def public(a):
        o = {'id': a['id'], 'name': a['name'], 'role': a['role']}
        if a.get('must_change'):
            o['must_change'] = True
        return o

    @staticmethod
    def admin(a, online=False):
        return {'id': a['id'], 'username': a['username'], 'name': a['name'], 'role': a['role'], 'disabled': bool(a.get('disabled')),
                'must_change': bool(a.get('must_change')), 'created': a.get('created'), 'last_login': a.get('last_login'),
                'last_seen': a.get('last_seen') or a.get('last_login'), 'online': bool(online) and not a.get('disabled')}

    def seen(self, uid, force=False):
        """Last time a screen of this account was connected; written at most once a minute."""
        a = self.get(uid)
        if a and (force or now() - (a.get('last_seen') or 0) > 60_000):
            a['last_seen'] = now()
            self.save()

    # ---------- sign in ----------
    def check(self, username, password):
        """Slow part (PBKDF2), safe to run in a worker thread: it only reads."""
        name = str(username or '').strip().lower()
        acc = self.by_username(name)
        ok = check_password(acc['pw'] if acc else _DUMMY, str(password or '')) and acc is not None
        return name, acc, ok

    def login(self, name, acc, ok):
        """Same answer for an unknown username and a wrong password. A disabled account is only
        reported once the right password is given."""
        t = now()
        tr = self.tries.setdefault(name, {'n': 0, 'until': 0})
        if tr['until'] > t:
            return {'type': 'login_failed', 'locked': -(-(tr['until'] - t) // 1000)}
        if not ok:
            tr['n'] += 1
            if tr['n'] >= MAX_TRIES:
                tr['n'], tr['until'] = 0, t + LOCK_S * 1000
                return {'type': 'login_failed', 'locked': LOCK_S, 'lock': True}
            return {'type': 'login_failed'}
        tr['n'] = 0
        if acc.get('disabled'):
            return {'type': 'login_failed', 'disabled': True}
        tk, exp = secrets.token_hex(16), t + SESSION_H * 3600_000
        self.sessions[token_key(tk)] = {'user': acc['id'], 'exp': exp}
        self.save_sessions()
        acc['last_login'] = acc['last_seen'] = t
        self.save()
        return {'type': 'session', 'token': tk, 'exp': exp, 'user': self.public(acc)}

    def session(self, tk):
        """The account behind a token, or None (unknown, expired, disabled)."""
        x = self.sessions.get(token_key(tk)) if tk else None
        if not x or x['exp'] < now():
            return None, None
        acc = self.get(x['user'])
        if not acc or acc.get('disabled'):
            return None, None
        return acc, x['exp']

    def logout(self, tk):
        x = self.sessions.pop(token_key(tk), None)
        if x:
            self.save_sessions()
        return x['user'] if x else None

    def drop_sessions(self, uid):
        self.sessions = {k: v for k, v in self.sessions.items() if v['user'] != uid}
        self.save_sessions()


def _atomic(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)
