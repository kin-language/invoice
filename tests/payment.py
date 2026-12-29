import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


with tempfile.TemporaryDirectory(dir='build') as directory:
    db = Path(directory) / 'payments.db'
    command = ['./build/record-payment', f'--allow-sqlite-write=payments={db}']
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE invoices(number TEXT PRIMARY KEY, paid INTEGER NOT NULL);
            CREATE TABLE receipts(reference TEXT PRIMARY KEY, invoice_number TEXT REFERENCES invoices(number));
            INSERT INTO invoices VALUES ('INV-001', 0), ('INV-002', 1);
            INSERT INTO receipts VALUES ('PAY-001', 'INV-002');
        ''')

    conflict = subprocess.run(command, capture_output=True)
    assert conflict.returncode == 1 and not conflict.stdout
    assert conflict.stderr == b'Receipt conflict. Payment rolled back.\n'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('SELECT * FROM invoices ORDER BY number').fetchall() == [
            ('INV-001', 0), ('INV-002', 1)]
        assert connection.execute('SELECT * FROM receipts').fetchall() == [('PAY-001', 'INV-002')]
        connection.executescript("UPDATE receipts SET reference = 'PAY-002' WHERE invoice_number = 'INV-002';")

    success = subprocess.run(command, capture_output=True, check=True)
    assert success.stdout == b'Receipts recorded: 1\n' and not success.stderr
    print(success.stdout.decode(), end='')
    repeat = subprocess.run(command, capture_output=True)
    assert repeat.returncode == 1 and not repeat.stdout
    assert repeat.stderr == b'Invoice is not outstanding.\n'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('SELECT * FROM invoices ORDER BY number').fetchall() == [
            ('INV-001', 1), ('INV-002', 1)]
        assert connection.execute('SELECT * FROM receipts ORDER BY reference').fetchall() == [
            ('PAY-001', 'INV-001'), ('PAY-002', 'INV-002')]
