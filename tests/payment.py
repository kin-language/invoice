import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


with tempfile.TemporaryDirectory(dir='build') as directory:
    db = Path(directory) / 'payments.db'
    writer = f'--allow-sqlite-write=payments={db}'
    reader = '--allow-sqlite-transaction-read=payments'
    command = ['./build/record-payment', writer, reader]
    live = f'--allow-sqlite-live-read=payments={db}'
    scope = '--allow-sqlite-read-scope=payments'
    outstanding = ['./build/outstanding', live]
    report = ['./build/payment-report', live, scope]
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE invoices(number TEXT PRIMARY KEY, paid INTEGER NOT NULL);
            CREATE TABLE receipts(reference TEXT PRIMARY KEY, invoice_number TEXT REFERENCES invoices(number));
            INSERT INTO invoices VALUES ('INV-001', 0), ('INV-002', 1);
            INSERT INTO receipts VALUES ('PAY-001', 'INV-002');
        ''')
        connection.execute("UPDATE invoices SET paid = 1 WHERE number = 'INV-001'")
        connection.execute("INSERT INTO receipts VALUES ('PAY-PENDING', 'INV-001')")
        assert connection.in_transaction
        pending = subprocess.run(outstanding, capture_output=True, check=True, timeout=10)
        assert pending.stdout == b'INV-001\n' and not pending.stderr
        before = subprocess.run(report, capture_output=True, check=True, timeout=10)
        assert before.stdout == b'INV-001: unpaid\nReceipts: none\n' and not before.stderr
        connection.rollback()

    for grants in ([live], [scope], [live, reader], [writer, scope]):
        denied = subprocess.run([report[0], *grants], capture_output=True)
        assert denied.returncode == 2 and not denied.stdout

    for grants in ([], [writer], [reader], [f'--allow-sqlite-read=payments={db}']):
        denied = subprocess.run([outstanding[0], *grants], capture_output=True)
        assert denied.returncode == 2 and not denied.stdout

    conflict = subprocess.run(command, capture_output=True)
    assert conflict.returncode == 1 and not conflict.stdout
    assert conflict.stderr == b'Receipt conflict. Payment rolled back.\n'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('SELECT * FROM invoices ORDER BY number').fetchall() == [
            ('INV-001', 0), ('INV-002', 1)]
        assert connection.execute('SELECT * FROM receipts').fetchall() == [('PAY-001', 'INV-002')]
        connection.executescript("UPDATE receipts SET reference = 'PAY-002' WHERE invoice_number = 'INV-002';")
        connection.executescript("INSERT INTO receipts VALUES ('PAY-OLD', 'INV-001');")

    # The new receipt would be the second for this invoice, exceeding maxRows: 1.
    overflow = subprocess.run(command, capture_output=True)
    assert overflow.returncode == 1 and not overflow.stdout
    assert overflow.stderr == b'Could not read payment. Payment rolled back.\n'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute("SELECT paid FROM invoices WHERE number = 'INV-001'").fetchone() == (0,)
        assert connection.execute('SELECT * FROM receipts ORDER BY reference').fetchall() == [
            ('PAY-002', 'INV-002'), ('PAY-OLD', 'INV-001')]
        connection.executescript("DELETE FROM receipts WHERE reference = 'PAY-OLD';")

    for grants in ([writer], [reader], [writer, '--allow-sqlite-transaction-read=drafts'],
                   [writer, f'--allow-sqlite-read=payments={db}']):
        denied = subprocess.run([command[0], *grants], capture_output=True)
        assert denied.returncode == 2 and not denied.stdout

    success = subprocess.run(command, capture_output=True, check=True)
    assert success.stdout == b'Receipts recorded: 1\n' and not success.stderr
    print(success.stdout.decode(), end='')
    settled = subprocess.run(outstanding, capture_output=True, check=True)
    assert settled.stdout == b'No outstanding invoices.\n' and not settled.stderr
    after = subprocess.run(report, capture_output=True, check=True)
    assert after.stdout == b'INV-001: paid\nReceipts: PAY-001\n' and not after.stderr
    print(after.stdout.decode(), end='')
    repeat = subprocess.run(command, capture_output=True)
    assert repeat.returncode == 1 and not repeat.stdout
    assert repeat.stderr == b'Invoice is not outstanding.\n'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('SELECT * FROM invoices ORDER BY number').fetchall() == [
            ('INV-001', 1), ('INV-002', 1)]
        assert connection.execute('SELECT * FROM receipts ORDER BY reference').fetchall() == [
            ('PAY-001', 'INV-001'), ('PAY-002', 'INV-002')]
