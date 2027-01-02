import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


with tempfile.TemporaryDirectory(dir='build') as directory:
    source = Path(directory) / 'billing.db'
    with closing(sqlite3.connect(source)) as connection:
        mode = connection.execute('PRAGMA journal_mode=WAL').fetchone()
        assert mode == ('wal',)

    migrate = [os.environ.get('KIN') or 'kin', 'migrate']
    status = [*migrate, 'status', 'billing', f'--allow-sqlite-live-read=billing={source}']
    apply = [*migrate, 'apply', 'billing', f'--allow-sqlite-migrate=billing={source}']
    plan = subprocess.check_output([*migrate, 'plan', 'billing'])
    assert b'CREATE TABLE' in plan and b'CREATE INDEX' in plan
    pending = subprocess.check_output(status)
    assert pending == b'pending 1 create_invoice_lines\npending 2 create_invoice_headers\npending 3 create_invoice_notes\n'
    applied = subprocess.check_output(apply)
    assert applied == b'applied 1 create_invoice_lines\napplied 2 create_invoice_headers\napplied 3 create_invoice_notes\n'
    assert subprocess.check_output(status) == applied

    db = Path(directory) / 'snapshot.db'
    grant = f'--allow-sqlite-read=billing={db}'
    with closing(sqlite3.connect(source)) as connection, closing(sqlite3.connect(db)) as snapshot:
        connection.executescript('''
            PRAGMA foreign_keys=ON;
            INSERT INTO invoice_headers VALUES ('INV-001', 'Acorn'), ('inv-003', 'Elm');
            INSERT INTO invoice_notes VALUES ('INV-001', 'billing', 'Net 30'), ('INV-001', 'shipping', 'Pickup');
            INSERT INTO invoice_lines VALUES
                ('INV-001', 'Pen', 245, 2, 25),
                ('INV-003', 'Folder', 450, 1, 50),
                ('INV-003', 'Clip', 100, 1, 25),
                ('INV-002', 'Notebook', 3500, 1, 75),
                ('INV-001', 'Eraser', 120, 1, 0);
        ''')
        connection.backup(snapshot)
        snapshot.execute('PRAGMA journal_mode=DELETE')
    db.chmod(0o400)
    before = db.read_bytes()
    command = ['./build/import-sqlite']
    result = subprocess.run(command + [grant], capture_output=True, check=True)
    assert result.stdout == b'Recorded line discounts: 25 cents\nImported total: 585 cents\n' and not result.stderr
    customers = ['./build/customer-lines', grant]
    assert subprocess.check_output(customers) == b'INV-001: Acorn: Eraser\nINV-001: Acorn: Pen\n'
    notes = ['./build/billing-notes', grant]
    assert subprocess.check_output(notes, timeout=10) == b'INV-001: Acorn: Net 30\n'
    report = ['./build/discount-report', grant]
    grouped = subprocess.run(report, capture_output=True, check=True)
    assert grouped.stdout == (
        b'INV-002: lines: 1, discount: 75 cents\n'
        b'INV-003: lines: 2, discount: 75 cents\n'
        b'INV-001: lines: 2, discount: 25 cents\n'
    ) and not grouped.stderr
    multi = [*report, '--', '--multi-line']
    assert subprocess.check_output(multi) == (
        b'INV-003: lines: 2, discount: 75 cents\n'
        b'INV-001: lines: 2, discount: 25 cents\n'
    )
    invalid_option = subprocess.run([*multi, '--extra'], capture_output=True)
    assert invalid_option.returncode == 2 and not invalid_option.stdout
    assert invalid_option.stderr.startswith(b'Usage: discount-report ')
    assert db.read_bytes() == before
    print(result.stdout.decode(), end='')
    print(grouped.stdout.decode(), end='')

    denied = subprocess.run(command, capture_output=True)
    assert denied.returncode == 2 and not denied.stdout
    db.chmod(0o600)
    with closing(sqlite3.connect(db, isolation_level=None)) as connection:
        connection.executescript('''
            PRAGMA foreign_keys=ON;
            INSERT INTO invoice_headers VALUES ('INV-002', 'Birch'), ('INV-003', 'Cedar');
            INSERT INTO invoice_notes VALUES ('INV-002', 'shipping', 'Express');
        ''')
        assert subprocess.check_output(notes, timeout=10) == (
            b'INV-001: Acorn: Net 30\nINV-002: Birch: No billing note\n\nINV-003: Cedar: No billing note\n')
        connection.execute('DELETE FROM invoice_notes')
        connection.execute('DELETE FROM invoice_headers')
        assert subprocess.check_output(notes, timeout=10) == b'No matching invoices.\n'
        assert subprocess.check_output(customers) == b'No matching lines.\n'
        connection.execute("UPDATE invoice_lines SET discount_cents = 0 WHERE name = 'Pen'")
        zero = subprocess.run(command + [grant], capture_output=True, check=True)
        assert zero.stdout == b'Recorded line discounts: 0 cents\nImported total: 610 cents\n' and not zero.stderr

        connection.execute("UPDATE invoice_lines SET discount_cents = 9223372036854775807 WHERE invoice_number = 'INV-001'")
        overflow = subprocess.run(command + [grant], capture_output=True)
        assert overflow.returncode == 1 and not overflow.stdout
        assert overflow.stderr == b'Line discount total overflowed.\n'
        failed = subprocess.run(report, capture_output=True)
        assert failed.returncode == 1 and not failed.stdout
        assert failed.stderr == b'Invoice discount total overflowed.\n'

        connection.execute("UPDATE invoice_lines SET discount_cents = 0 WHERE invoice_number = 'INV-001'")
        connection.execute("UPDATE invoice_lines SET unit_cents = 'invalid' WHERE name = 'Eraser'")
        invalid = subprocess.run(command + [grant], capture_output=True)
        assert invalid.returncode == 1 and not invalid.stdout
        assert invalid.stderr == b'Could not read invoice lines.\n'

        connection.execute("DELETE FROM invoice_lines WHERE invoice_number = 'INV-001'")
        empty = subprocess.run(command + [grant], capture_output=True)
        assert empty.returncode == 1 and not empty.stdout
        assert empty.stderr == b'No lines for INV-001.\n'

        connection.execute('DELETE FROM invoice_lines')
        assert subprocess.check_output(report) == b'No invoices.\n'
        insert = "INSERT INTO invoice_lines VALUES (?, 'Pen', 245, 1, 0)"
        connection.executemany(insert, [(f'INV-{n:03}',) for n in range(100)])
        assert subprocess.check_output(multi) == b'No multi-line invoices.\n'
        connection.execute(insert, ('INV-000',))
        rows = subprocess.check_output(report).splitlines()
        assert len(rows) == 100 and rows[0] == b'INV-000: lines: 2, discount: 0 cents'
        connection.execute(insert, ('INV-100',))
        excess = subprocess.run(report, capture_output=True)
        assert excess.returncode == 1 and not excess.stdout
        assert excess.stderr == b'More than 100 invoices.\n'
        assert subprocess.check_output(multi) == b'INV-000: lines: 2, discount: 0 cents\n'
