import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


with tempfile.TemporaryDirectory(dir='build') as directory:
    db = Path(directory) / 'billing.db'
    grant = f'--allow-sqlite-read=billing={db}'
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript('''
            CREATE TABLE invoice_lines(invoice_number TEXT, name TEXT, unit_cents INTEGER,
                                       quantity INTEGER, discount_cents INTEGER);
            INSERT INTO invoice_lines VALUES
                ('INV-001', 'Pen', 245, 2, 25),
                ('INV-002', 'Notebook', 3500, 1, 0),
                ('INV-001', 'Eraser', 120, 1, 0);
        ''')
    db.chmod(0o400)
    before = db.read_bytes()
    command = ['./build/import-sqlite']
    result = subprocess.run(command + [grant], capture_output=True, check=True)
    assert result.stdout == b'Imported total: 585 cents\n' and not result.stderr
    assert db.read_bytes() == before
    print(result.stdout.decode(), end='')

    denied = subprocess.run(command, capture_output=True)
    assert denied.returncode == 2 and not denied.stdout
    db.chmod(0o600)
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript("UPDATE invoice_lines SET unit_cents = 'invalid' WHERE name = 'Eraser';")
    invalid = subprocess.run(command + [grant], capture_output=True)
    assert invalid.returncode == 1 and not invalid.stdout
    assert invalid.stderr == b'Could not read invoice lines.\n'
