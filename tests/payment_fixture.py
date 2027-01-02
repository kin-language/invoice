import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path


def connect(db):
    connection = sqlite3.connect(db, isolation_level=None)
    connection.execute('PRAGMA foreign_keys=ON')
    return closing(connection)


def check_locked_startup(db, command, env=None):
    # The database is valid, but no worker can open a reader yet.
    with connect(db) as lock:
        lock.executescript('PRAGMA locking_mode=EXCLUSIVE; BEGIN EXCLUSIVE; SELECT * FROM invoices;')
        blocked = subprocess.run(command, env=env, capture_output=True, timeout=5)
        assert blocked.returncode == 1 and not blocked.stdout


def create_payments(directory, reference):
    db = Path(directory) / 'payments.db'
    with connect(db) as connection:
        mode = connection.execute('PRAGMA journal_mode=WAL').fetchone()
        assert mode == ('wal',)
    subprocess.run([os.environ.get('KIN') or 'kin', 'migrate', 'apply', 'payments',
                    f'--allow-sqlite-migrate=payments={db}'], check=True)
    with connect(db) as connection:
        connection.execute("INSERT INTO invoices (id, number, paid) VALUES (17, 'INV-001', 0), (42, 'INV-002', 1)")
        connection.execute("INSERT INTO receipts (reference, invoice_id, source) VALUES (?, 42, 'import')", (reference,))
    return db
