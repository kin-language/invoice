import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


with tempfile.TemporaryDirectory(dir='build') as directory:
    db = Path(directory) / 'catalog.db'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
    subprocess.run([os.environ.get('KIN') or 'kin', 'migrate', 'apply', 'catalog',
                    f'--allow-sqlite-migrate=catalog={db}'], check=True)
    quote = ['./build/catalog-quote', f'--allow-sqlite-live-read=catalog={db}']
    with closing(sqlite3.connect(db, isolation_level=None)) as connection:
        connection.execute('PRAGMA foreign_keys=ON')
        boundary = '🖊' * 8
        product = 'INSERT INTO products (sku, unit_cents) VALUES (?, ?)'
        line = 'INSERT INTO quote_lines (quote_number, sku, quantity) VALUES (?, ?, ?)'
        connection.executemany(product, [('PEN', 245), ('BOOK', 1299), ('pen', 10), (boundary, 1)])
        connection.execute(line, ('Q-002', boundary, 1))
        for sql, args, reason in [
            (product, ('', 1), 'CHECK'),
            (product, (boundary + 'x', 1), 'CHECK'),
            (product, ('PEN', 5), 'UNIQUE'),
            (line, ('Q-001', boundary + 'x', 1), 'CHECK'),
            (line, ('Q-001', 'MISSING', 1), 'FOREIGN KEY'),
        ]:
            try:
                connection.execute(sql, args)
            except sqlite3.IntegrityError as error:
                assert reason in str(error), error
            else:
                raise AssertionError(args)

        empty = subprocess.run(quote, capture_output=True)
        assert empty.returncode == 1 and not empty.stdout and empty.stderr == b'No lines for Q-001.\n'
        connection.executemany(line, [('Q-001', 'PEN', 2), ('Q-001', 'BOOK', 1)])
        result = subprocess.check_output(quote)
        assert result == b'PEN: 490 cents\nBOOK: 1299 cents\nQ-001: 1789 cents\n'
        print(result.decode(), end='')
        connection.execute(line, ('Q-001', 'pen', 3))
        connection.execute("UPDATE products SET unit_cents = 250 WHERE sku = 'PEN'")
        assert subprocess.check_output(quote) == (
            b'PEN: 500 cents\nBOOK: 1299 cents\npen: 30 cents\nQ-001: 1829 cents\n')
