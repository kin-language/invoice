import json
import os
import sqlite3
import ssl
import subprocess
import tempfile
import time
from contextlib import closing
from http.client import HTTPSConnection
from pathlib import Path


with tempfile.TemporaryDirectory(dir='/dev/shm') as directory:
    root = Path(directory)
    cert, key = root / 'editor.pem', root / 'editor.key'
    subprocess.run([
        'openssl', 'req', '-new', '-x509', '-days', '1', '-newkey', 'ec', '-noenc',
        '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-subj', '/CN=editor',
        '-addext', 'subjectAltName=IP:127.0.0.1', '-addext', 'basicConstraints=critical,CA:FALSE',
        '-addext', 'extendedKeyUsage=serverAuth', '-keyout', key, '-out', cert,
    ], check=True, capture_output=True)
    context = ssl.create_default_context(cafile=str(cert))
    context.set_alpn_protocols(['http/1.1'])
    database = root / 'data' / 'drafts.db'
    database.parent.mkdir(mode=0o700)
    with closing(sqlite3.connect(database)) as db:
        mode = db.execute('PRAGMA journal_mode=WAL').fetchone()
        assert mode == ('wal',)
    subprocess.run([os.environ.get('KIN') or 'kin', 'migrate', 'apply', 'drafts',
                    f'--allow-sqlite-migrate=drafts={database}'], check=True)
    with closing(sqlite3.connect(database, isolation_level=None)) as db:
        # Add a test-only cascade to exhaust the writer's change budget.
        db.executescript('''
            PRAGMA foreign_keys=ON;
            CREATE UNIQUE INDEX preview_parent ON drafts(number, revision);
            CREATE TABLE previews(number TEXT, revision INTEGER,
                FOREIGN KEY(number, revision) REFERENCES drafts(number, revision) ON UPDATE CASCADE);
            INSERT INTO drafts VALUES (17, 'DRAFT-001', 0, 3), (42, 'DRAFT-002', 50, 3);
            INSERT INTO previews VALUES ('DRAFT-001', 3);
        ''')
        origin = 'https://127.0.0.1:8444'
        path = '/drafts/DRAFT-001/discount'
        base = ['./build/draft-server', '--allow-https-listen=editor@127.0.0.1:8444',
                f'--allow-tls-chain=editor={cert}', f'--allow-tls-key=editor={key}']
        writer = f'--allow-sqlite-write=drafts={database}'
        route = f'--allow-http-sqlite-write=drafts@{origin}#POST:drafts.discount'
        scope = f'--allow-http-sqlite-write-scope=drafts@{origin}#POST:drafts.discount'
        read = f'--allow-http-sqlite-transaction-read=drafts@{origin}#POST:drafts.discount'
        grants = [route, scope, read]
        denied = subprocess.run(base + grants, capture_output=True, timeout=3)
        assert denied.returncode == 2 and not denied.stdout
        for required in grants:
            others = [grant for grant in grants if grant != required]
            for extra in ([], [required.replace('POST', 'GET')], [required.replace('8444', '8443')],
                          [required + 'x'], [required.replace('https:', 'http:')]):
                denied = subprocess.run(base + [writer] + others + extra, capture_output=True, timeout=3)
                assert denied.returncode == 2 and not denied.stdout
        for substitute in ('--allow-sqlite-transaction-read=drafts', f'--allow-http-sqlite-read=drafts@{origin}'):
            denied = subprocess.run(base + [writer, route, scope, substitute], capture_output=True, timeout=3)
            assert denied.returncode == 2 and not denied.stdout

        def post(status, cents=25, revision=3, source=origin, target=path):
            body = json.dumps({'discountCents': cents, 'expectedRevision': revision})
            headers = {'Content-Type': 'application/json', 'Origin': source}
            with closing(HTTPSConnection('127.0.0.1', 8444, context=context, timeout=3)) as client:
                client.request('POST', target, body, headers)
                response = client.getresponse()
                assert response.status == status, (response.status, status)
                response.read()

        with subprocess.Popen(base + [writer] + grants) as server:
            try:
                for attempt in range(100):
                    try:
                        post(403, source='https://127.0.0.1:8443')
                        break
                    except ConnectionRefusedError:
                        assert server.poll() is None and attempt < 99
                        time.sleep(0.01)
                post(404, target='/drafts/DRAFT-002/discount')
                post(400, cents='25')
                post(422, cents=-1)
                post(422, revision=2**63 - 1)
                post(500)  # The preview cascade leaves no room for the adjustment.
                assert db.execute('SELECT * FROM previews').fetchall() == [('DRAFT-001', 3)]
                assert not db.execute('SELECT * FROM discount_adjustments').fetchall()
                db.execute('DELETE FROM previews')
                db.execute("INSERT INTO discount_adjustments (draft_id, revision, discount_cents, source) VALUES (17, 4, 75, 'import')")
                post(409)  # The revision matches, but the second statement conflicts.
                assert db.execute('SELECT * FROM drafts ORDER BY number').fetchall() == [
                    (17, 'DRAFT-001', 0, 3), (42, 'DRAFT-002', 50, 3)]
                assert db.execute('SELECT * FROM discount_adjustments').fetchall() == [(17, 4, 75, 'import')]
                db.execute('DELETE FROM discount_adjustments')
                db.execute('BEGIN IMMEDIATE')
                post(503)
                db.rollback()
                post(204)
                post(409, cents=99)
                assert db.execute('SELECT * FROM drafts ORDER BY number').fetchall() == [
                    (17, 'DRAFT-001', 25, 4), (42, 'DRAFT-002', 50, 3)]
                assert db.execute('SELECT * FROM discount_adjustments').fetchall() == [(17, 4, 25, 'unspecified')]

                # SQLite now stores the pending discount as text. The typed read must undo the update.
                db.executescript('''
                    ALTER TABLE drafts RENAME COLUMN discount_cents TO previous_cents;
                    ALTER TABLE drafts ADD COLUMN discount_cents TEXT;
                    UPDATE drafts SET discount_cents = previous_cents;
                ''')
                post(500, cents=60, revision=4)
                assert db.execute("SELECT discount_cents, revision FROM drafts WHERE number='DRAFT-001'").fetchone() == ('25', 4)
                assert db.execute('SELECT * FROM discount_adjustments').fetchall() == [(17, 4, 25, 'unspecified')]
            finally:
                server.terminate()
                assert server.wait(timeout=7) == 0
    print('DRAFT-001: 25 cents off at revision 4, one adjustment recorded. Stale edit rejected.')
