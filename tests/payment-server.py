import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path


with tempfile.TemporaryDirectory(dir='build') as directory, closing(
    sqlite3.connect(Path(directory) / 'payments.db', isolation_level=None)
) as db:
    db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE invoices(number TEXT PRIMARY KEY, paid INTEGER NOT NULL);
        CREATE TABLE receipts(reference TEXT PRIMARY KEY, invoice_number TEXT);
        INSERT INTO invoices VALUES ('INV-001', 0), ('INV-002', 1);
        INSERT INTO receipts VALUES ('PAY-002', 'INV-002');
    ''')
    base = ['./build/payment-server', '--allow-http-listen=127.0.0.1:8080',
            f'--allow-sqlite-live-read=payments={directory}/payments.db']
    grant = '--allow-http-sqlite-read=payments@http://127.0.0.1:8080'
    scope = '--allow-http-sqlite-read-scope=payments@http://127.0.0.1:8080'
    for required, other in ((grant, scope), (scope, grant)):
        for extra in ([], [required.replace('http:', 'https:')], [required.replace('8080', '8081')],
                      [required.replace('127.0.0.1', 'localhost')], [required.replace('payments', 'drafts')]):
            denied = subprocess.run(base + [other] + extra, capture_output=True, timeout=3)
            assert denied.returncode == 2 and not denied.stdout
    denied = subprocess.run(base + [grant, '--allow-sqlite-read-scope=payments'], capture_output=True, timeout=3)
    assert denied.returncode == 2 and not denied.stdout

    with subprocess.Popen(base + [grant, scope]) as server, closing(HTTPConnection('127.0.0.1', 8080, timeout=3)) as client:
        try:
            for _ in range(100):
                try:
                    client.connect()
                    break
                except ConnectionRefusedError:
                    assert server.poll() is None
                    time.sleep(0.01)
            peer = client.sock
            assert peer is not None and server.poll() is None

            def check(path, status, body=b''):
                client.request('GET', path)
                response = client.getresponse()
                assert (response.status, response.read()) == (status, body)
                assert response.getheader('Cache-Control') == 'no-store'
                assert client.sock is peer

            path = '/invoices/INV-001/status'
            report = '/invoices/INV-001/report'
            check('/invoices/INV-002/status', 404)
            check('/invoices/INV-002/report', 404)
            check(path, 200, b'{"paid":false}')
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE invoices SET paid = 1 WHERE number = 'INV-001'")
            db.execute("INSERT INTO receipts VALUES ('PAY-003', 'INV-001'), ('PAY-001', 'INV-001')")
            check(path, 200, b'{"paid":false}')
            check(report, 200, b'{"status":"unpaid","receipts":[]}')
            db.commit()
            check(path, 200, b'{"paid":true}')
            check(report, 200, b'{"status":"paid","receipts":["PAY-001","PAY-003"]}')
            db.execute('DROP TABLE receipts')
            check(report, 500)
            check(path, 200, b'{"paid":true}')
            db.execute("DELETE FROM invoices WHERE number = 'INV-001'")
            check(path, 404)
            check(report, 404)
            db.execute('DROP TABLE invoices')
            check(path, 500)
            check('/health', 204)
        finally:
            server.terminate()
            assert server.wait(timeout=7) == 0
    print('Payment status and receipts changed together on one HTTP connection.')
