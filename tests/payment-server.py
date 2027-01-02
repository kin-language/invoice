import subprocess
import tempfile
import time
from contextlib import closing
from http.client import HTTPConnection
from payment_fixture import check_locked_startup, connect, create_payments


with tempfile.TemporaryDirectory(dir='build') as directory, connect(create_payments(directory, 'PAY-002')) as db:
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

    command = base + [grant, scope]
    check_locked_startup(f'{directory}/payments.db', command)
    with subprocess.Popen(command) as server, closing(HTTPConnection('127.0.0.1', 8080, timeout=3)) as client:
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
            empty = b'{"titles":[],"links":[]}'
            check('/samples', 200, empty)
            db.execute("INSERT INTO invoice_samples (id, title) VALUES (1, 'Unpublished')")
            db.executemany('INSERT INTO invoice_samples VALUES (?, ?, 1)',
                           [(-1, 'Books'), (0, 'Pens'), (2, 'Paper'), (3, 'Clips'), (4, 'Ink')])
            first = b'{"titles":["Books","Pens"],"links":["/samples?after=MTppOjA"]}'
            middle = (b'{"titles":["Paper","Clips"],"links":'
                      b'["/samples?before=MTppOjI","/samples?after=MTppOjM"]}')
            check('/samples', 200, first)
            check('/samples?after=MTppOjA', 200, middle)
            check('/samples?after=MTppOjM', 200, b'{"titles":["Ink"],"links":["/samples?before=MTppOjQ"]}')
            check('/samples?before=MTppOjQ', 200, middle)
            check('/samples?before=MTppOjI', 200, first)
            check('/samples?after=MTppOjQ', 200, empty)
            # A caller can supply the hidden ID or reuse a link after publication changes.
            check('/samples?after=MTppOjE&published=0', 200, middle)
            db.execute('UPDATE invoice_samples SET published = 0 WHERE id = 2')
            check('/samples?after=MTppOjA', 200,
                  b'{"titles":["Clips","Ink"],"links":["/samples?before=MTppOjM"]}')
            db.execute('DROP TABLE invoice_samples')
            check('/samples?after=MTppOjA', 500)
            for query in ('before', 'after=', 'after=!', 'before=MTpuOjI6NQ', 'after=MTppOjA=',
                          'before=MTppOjI&after=MTppOjA', 'after=MTppOjA&before=MTppOjI',
                          'after=MTppOjA&after=MTppOjA',
                          'before=MTppOjI&before=MTppOjQ', 'after=' + 'A' * 1401):
                check('/samples?' + query, 400)
            check('/invoices/INV-002/status', 404)
            check('/invoices/INV-002/report', 404)
            check(path, 200, b'{"paid":false}')
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE invoices SET paid = 1, paid_at = 0 WHERE number = 'INV-001'")
            db.execute("INSERT INTO receipts (reference, invoice_id) VALUES ('PAY-003', 17), ('PAY-001', 17)")
            check(path, 200, b'{"paid":false}')
            check(report, 200, b'{"status":"unpaid","receipts":[]}')
            db.commit()
            check(path, 200, b'{"paid":true}')
            check(report, 200, b'{"status":"paid","receipts":["PAY-001","PAY-003"]}')
            assert db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone() == (0, 0, 0)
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
