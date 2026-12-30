import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


with tempfile.TemporaryDirectory(dir='build') as directory:
    db = Path(directory) / 'drafts.db'
    command = ['./build/renumber-draft', f'--allow-sqlite-write=drafts={db}']
    with closing(sqlite3.connect(db)) as connection:
        mode = connection.execute('PRAGMA journal_mode=WAL').fetchone()
        assert mode == ('wal',)
    subprocess.run([os.environ.get('KIN') or 'kin', 'migrate', 'apply', 'drafts',
                    f'--allow-sqlite-migrate=drafts={db}'], check=True)
    with closing(sqlite3.connect(db)) as connection:
        connection.executescript('''
            PRAGMA foreign_keys=ON;
            CREATE TABLE lines(draft TEXT REFERENCES drafts(number) ON UPDATE CASCADE, name TEXT);
            INSERT INTO drafts (number, discount_cents, revision) VALUES ('DRAFT-001', 25, 4), ('DRAFT-002', 50, 3);
            INSERT INTO lines VALUES ('DRAFT-001', 'Pen'), ('DRAFT-001', 'Eraser'),
                                     ('DRAFT-002', 'Notebook'), ('DRAFT-001', 'Ruler');
        ''')

    denied = subprocess.run(command[:1], capture_output=True)
    assert denied.returncode == 2 and not denied.stdout
    over = subprocess.run(command, capture_output=True)
    assert over.returncode == 1 and not over.stdout
    assert over.stderr == b'Change limit exceeded. Renumbering rolled back.\n'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('SELECT number FROM drafts ORDER BY number').fetchall() == [
            ('DRAFT-001',), ('DRAFT-002',)]
        assert connection.execute('SELECT count(*) FROM lines WHERE draft = ?', ('DRAFT-001',)).fetchone() == (3,)
        connection.executescript("DELETE FROM lines WHERE name = 'Ruler';")

    result = subprocess.run(command, capture_output=True, check=True)
    assert result.stdout == b'Drafts renumbered: 1\n' and not result.stderr
    print(result.stdout.decode(), end='')
    repeated = subprocess.run(command, capture_output=True, check=True)
    assert repeated.stdout == b'Drafts renumbered: 0\n' and not repeated.stderr
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('SELECT number, discount_cents, revision FROM drafts ORDER BY number').fetchall() == [
            ('DRAFT-002', 50, 3), ('DRAFT-003', 25, 4)]
        assert connection.execute('SELECT draft, name FROM lines ORDER BY name').fetchall() == [
            ('DRAFT-003', 'Eraser'), ('DRAFT-002', 'Notebook'), ('DRAFT-003', 'Pen')]
        assert not connection.execute('PRAGMA foreign_key_check').fetchall()
