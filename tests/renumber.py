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
        keys = "SELECT name, desc FROM pragma_index_xinfo('drafts_by_discount') WHERE key ORDER BY seqno"
        assert connection.execute(keys).fetchall() == [('discount_cents', 1), ('id', 0)]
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

    snapshot = Path(directory) / 'discounts.db'
    report = ['./build/draft-discounts', f'--allow-sqlite-read=drafts={snapshot}']
    with closing(sqlite3.connect(db)) as source, closing(sqlite3.connect(snapshot)) as copy:
        source.backup(copy)
        copy.execute('PRAGMA journal_mode=DELETE')
        # The first page ends at (50, 0). The next page finishes the tie, then jumps back to ID -12.
        copy.executescript('''
            INSERT INTO drafts VALUES (0, 'DRAFT-005', 50, 0), (-7, 'DRAFT-006', 50, 0),
                                      (-12, 'DRAFT-004', 25, 0);
        ''')
    expected = (b'DRAFT-006: 50 cents\nDRAFT-005: 50 cents\nDRAFT-002: 50 cents\n'
                b'DRAFT-004: 25 cents\nDRAFT-003: 25 cents\n')
    assert subprocess.check_output(report, timeout=10) == expected
    backward = [*report, '--', '--backward']
    assert subprocess.check_output(backward, timeout=10) == (
        b'DRAFT-004: 25 cents\nDRAFT-003: 25 cents\n\n'
        b'DRAFT-005: 50 cents\nDRAFT-002: 50 cents\n\n'
        b'DRAFT-006: 50 cents\n')
    with closing(sqlite3.connect(snapshot)) as copy:
        copy.executescript("INSERT INTO drafts VALUES (-20, 'DRAFT-007', 0, 0);")
    assert subprocess.check_output(report, timeout=10) == expected + b'DRAFT-007: 0 cents\n'
    assert subprocess.check_output(backward, timeout=10) == (
        b'DRAFT-003: 25 cents\nDRAFT-007: 0 cents\n\n'
        b'DRAFT-002: 50 cents\nDRAFT-004: 25 cents\n\n'
        b'DRAFT-006: 50 cents\nDRAFT-005: 50 cents\n')

    # A past zero counts even if the current discount is positive. A new zero does not.
    with closing(sqlite3.connect(snapshot)) as copy:
        copy.executescript('''
            INSERT INTO discount_adjustments (draft_id, revision, discount_cents)
            VALUES (2, 2, 0), (2, 3, 50), (1, 4, 25);
        ''')
        history = copy.execute('''
            SELECT d.id, d.discount_cents, COUNT(a.revision), MAX(a.discount_cents = 0)
            FROM drafts d LEFT JOIN discount_adjustments a ON a.draft_id = d.id
            GROUP BY d.id ORDER BY d.discount_cents DESC, d.id
        ''').fetchall()
    assert subprocess.check_output([*report, '--', '--history'], text=True, timeout=10) == ''.join(
        f'Draft {key}: {cents} cents, changes={changes}, cleared={"yes" if cleared else "no"}\n'
        for key, cents, changes, cleared in history)
