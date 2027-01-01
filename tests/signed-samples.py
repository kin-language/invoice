import json
import secrets
import ssl
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from http.client import HTTPSConnection
from pathlib import Path
from payment_fixture import check_locked_startup, connect, create_payments


with tempfile.TemporaryDirectory(dir='/dev/shm') as directory:
    root = Path(directory)
    cert, key = root / 'samples.pem', root / 'samples.key'
    subprocess.run([
        'openssl', 'req', '-new', '-x509', '-days', '1', '-newkey', 'ec', '-noenc',
        '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-subj', '/CN=samples',
        '-addext', 'subjectAltName=IP:127.0.0.1', '-addext', 'basicConstraints=critical,CA:FALSE',
        '-addext', 'extendedKeyUsage=serverAuth', '-keyout', key, '-out', cert,
    ], check=True, capture_output=True)
    context = ssl.create_default_context(cafile=str(cert))
    context.set_alpn_protocols(['http/1.1'])
    data = root / 'data'
    data.mkdir(mode=0o700)
    database = create_payments(data, 'PAY-002')
    origin = 'https://127.0.0.1:8445'
    base = ['./build/signed-samples', '--allow-https-listen=samples@127.0.0.1:8445',
            f'--allow-tls-chain=samples={cert}', f'--allow-tls-key=samples={key}',
            f'--allow-sqlite-live-read=payments={database}', f'--allow-http-sqlite-read=payments@{origin}']
    sign, verify = [f'--allow-http-cursor-{op}=SAMPLE_CURSOR_KEY@{origin}/samples.index'
                    for op in ('sign', 'verify')]
    env = {'SAMPLE_CURSOR_KEY': secrets.token_hex(32)}
    for grants, variables in [([sign], env), ([verify], env), ([sign, verify + 'x'], env),
                              ([sign, verify], {}), ([sign, verify], {'SAMPLE_CURSOR_KEY': secrets.token_hex(15)})]:
        denied = subprocess.run(base + grants, env=variables, capture_output=True, timeout=3)
        assert denied.returncode == 2 and not denied.stdout
        if variables:
            assert variables['SAMPLE_CURSOR_KEY'].encode() not in denied.stderr

    def get(path, status=200, method='GET'):
        with closing(HTTPSConnection('127.0.0.1', 8445, context=context, timeout=3)) as client:
            client.request(method, path)
            response = client.getresponse()
            body = response.read()
            assert response.status == status, (response.status, status)
            if status == 200:
                assert response.getheader('Cache-Control') == 'no-store'
                return json.loads(body)

    @contextmanager
    def running(variables):
        with subprocess.Popen(base + [sign, verify], env=variables) as server:
            try:
                for attempt in range(100):
                    try:
                        get('/samples')
                        break
                    except ConnectionRefusedError:
                        assert server.poll() is None and attempt < 99
                        time.sleep(0.01)
                yield
            finally:
                server.terminate()
                assert server.wait(timeout=5) == 0

    check_locked_startup(database, base + [sign, verify], env)
    with connect(database) as db, running(env):
        assert get('/samples') == {'titles': [], 'links': []}
        db.execute("INSERT INTO invoice_samples (id, title) VALUES (1, 'Unpublished')")
        db.executemany('INSERT INTO invoice_samples VALUES (?, ?, 1)',
                       [(-1, 'Books'), (0, 'Pens'), (2, 'Paper'), (3, 'Clips'), (4, 'Ink')])
        first = get('/samples')
        assert first['titles'] == ['Books', 'Pens']
        forward, = first['links']
        assert forward.startswith('/samples?after=k1.')
        middle = get(forward)
        assert middle['titles'] == ['Paper', 'Clips']
        back, more = middle['links']
        assert back.startswith('/samples?before=k1.') and get(back) == first
        last = get(more)
        assert last['titles'] == ['Ink']
        previous, = last['links']
        assert get(previous) == middle
        get('/samples', 403, method='HEAD')
        db.execute('BEGIN IMMEDIATE')
        db.execute('UPDATE invoice_samples SET published = 0 WHERE id = 2')
        assert get(forward) == middle
        db.commit()
        assert get(forward + '&published=0')['titles'] == ['Clips', 'Ink']
        assert db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone() == (0, 0, 0)

    with running({'SAMPLE_CURSOR_KEY': secrets.token_hex(32)}):
        get(forward, 400)

    with connect(database) as db, running(env):
        assert get(forward)['titles'] == ['Clips', 'Ink']
        # Invalid requests must fail before a database read, even if the table is unavailable.
        db.execute('DROP TABLE invoice_samples')
        get(forward, 500)
        get(back, 500)
        # Both tokens are valid in their own direction. Together they must fail before a read.
        get(forward + '&' + back.split('?', 1)[1], 400)
        get(back + '&' + forward.split('?', 1)[1], 400)
        token = forward.split('=', 1)[1]
        edited = token.replace('.MTppOjA.', '.MTppOjE.')
        assert edited != token
        for query in ('after', 'before=', 'after=MTppOjA', 'after=' + edited, 'before=' + token,
                      'after=' + 'A' * 1448, f'after={token}&after={token}', f'after={token}&before={token}'):
            get('/samples?' + query, 400)
    print('Signed sample links respected direction, publication, route grants and key rotation.')
