import json
import os
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path


def promotion_report(rows):
    by_code = {}
    for code, sku in rows:
        products = by_code.setdefault(code, [])
        if sku is not None:
            products.append(sku)
    return ''.join(f'{code}: {", ".join(skus) or "none"}\n' for code, skus in by_code.items())


with tempfile.TemporaryDirectory(dir='build') as directory:
    db = Path(directory) / 'catalog.db'
    with closing(sqlite3.connect(db)) as connection:
        assert connection.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
    subprocess.run([os.environ.get('KIN') or 'kin', 'migrate', 'apply', 'catalog',
                    f'--allow-sqlite-migrate=catalog={db}'], check=True)
    quote = ['./build/catalog-quote', f'--allow-sqlite-live-read=catalog={db}']
    skus = ['./build/quote-skus', quote[1], '--']
    quoted_prices = ['./build/quote-prices', quote[1], '--']
    lines_by_price = ['./build/quote-lines', quote[1]]
    review = ['./build/quote-review', quote[1]]
    minimums = ['./build/promotion-minimums', quote[1]]
    catalog = ['./build/catalog', f'--allow-sqlite-live-read=catalog={db}']
    usage = ['./build/catalog-usage', catalog[1], '--allow-sqlite-read-scope=catalog']
    quote_coverage = ['./build/quote-coverage', *usage[1:]]
    counts = [*usage, '--', '--counts']
    units = [*usage, '--', '--units']
    demand = [*usage, '--', '--demand']
    activity = [*usage, '--', '--flags']
    audit = ['./build/catalog-audit', *usage[1:]]
    assert subprocess.check_output(audit) == b''
    assert subprocess.check_output(usage) == b'No products.\n'
    assert subprocess.check_output(counts) == b'No products.\n'
    assert subprocess.check_output(units) == b'No products.\n'
    assert subprocess.check_output(catalog, timeout=10) == b'No products.\n'
    with closing(sqlite3.connect(db, isolation_level=None)) as connection:
        connection.execute('PRAGMA foreign_keys=ON')
        boundary = 'SKU-' + '🖊' * 7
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
        assert subprocess.check_output(lines_by_price, timeout=10) == b'No lines for Q-001.\n'
        connection.executemany(line, [('Q-002', 'BOOK', 1), ('Q-002', 'PEN', 3)])
        assert subprocess.check_output(review) == b'No lines to review.\n'
        connection.executemany(line, [('Q-001', 'PEN', 2), ('Q-001', 'PEN', 3),
                                      ('Q-001', 'BOOK', 1), ('Q-001', 'BOOK', 3)])
        assert subprocess.check_output(review, text=True) == (
            'PEN: 3 × 245 cents\nBOOK: 1 × 1299 cents\nBOOK: 3 × 1299 cents\n')
        connection.execute("DELETE FROM quote_lines WHERE sku IN ('PEN', 'BOOK')")
        connection.executemany(line, [('Q-001', 'PEN', 2), ('Q-001', 'BOOK', 1)])
        result = subprocess.check_output(quote)
        assert result == b'PEN: 490 cents\nBOOK: 1299 cents\nQ-001: 1789 cents\n'
        print(result.decode(), end='')
        connection.execute(line, ('Q-001', 'pen', 3))
        connection.execute("UPDATE products SET unit_cents = 250 WHERE sku = 'PEN'")
        assert subprocess.check_output(quote) == (
            b'PEN: 500 cents\nBOOK: 1299 cents\npen: 30 cents\nQ-001: 1829 cents\n')
        connection.execute(line, ('Q-001', 'PEN', 1))
        assert subprocess.check_output(quote) == (
            b'PEN: 500 cents\nBOOK: 1299 cents\npen: 30 cents\nPEN: 250 cents\nQ-001: 2079 cents\n')
        assert subprocess.check_output(skus) == b'No matching products.\n'
        assert subprocess.check_output([*skus, 'Q-001', 'Q-001']) == b'BOOK\nPEN\npen\n'
        assert subprocess.check_output(quoted_prices, timeout=10) == b'No matching products.\n'
        # The repeated PEN ends page one. Its duplicate must not hide the next distinct SKU.
        assert subprocess.check_output([*quoted_prices, 'Q-001', 'Q-002'], text=True, timeout=10) == (
            f'BOOK: 1299 cents\nPEN: 250 cents\n\n{boundary}: 1 cents\npen: 10 cents\n')

        # The two PEN lines tie across pages. The cheaper pen has an earlier ID than the second PEN.
        first, book, cheap, second = (row[0] for row in connection.execute(
            "SELECT id FROM quote_lines WHERE quote_number = 'Q-001' ORDER BY id"))
        assert subprocess.check_output(lines_by_price, text=True, timeout=10) == (
            f'#{book} BOOK: 1 × 1299 cents\n#{first} PEN: 2 × 250 cents\n\n'
            f'#{second} PEN: 1 × 250 cents\n#{cheap} pen: 3 × 10 cents\n')

        # BOOK meets two promotions. Its low minimum cannot qualify either PEN line.
        connection.execute("INSERT INTO promotions VALUES (1, 'BULK'), (2, 'READ')")
        connection.execute("""INSERT INTO promotion_products (promotion_id, sku, minimum_quantity)
                              VALUES (1, 'PEN', 3), (1, 'BOOK', 1), (2, 'BOOK', 1), (2, 'pen', 0)""")
        assert subprocess.check_output(minimums, text=True, timeout=10) == (
            f'pen: minimum 0\nBOOK: minimum 1\n\nPEN: not enrolled\n{boundary}: not enrolled\n')
        assert subprocess.check_output(quote_coverage) == b'Q-001: eligible=1, ineligible=3\n'
        connection.execute("UPDATE promotion_products SET minimum_quantity = 2 WHERE sku = 'PEN'")
        assert subprocess.check_output(quote_coverage) == b'Q-001: eligible=2, ineligible=2\n'
        # End page one at the same SKU with zero and then with a missing minimum.
        page = [*minimums, '--', '--page']
        connection.execute("UPDATE promotion_products SET minimum_quantity = 0 WHERE promotion_id = 2")
        connection.execute("INSERT INTO promotion_products VALUES (2, 'PEN', 0)")
        rows, _, zero = subprocess.check_output(page, text=True, timeout=10).partition('Next: ')
        assert rows == 'BOOK: minimum 0\nPEN: minimum 0\n' and zero.strip()
        assert subprocess.check_output([*page, zero.strip()], text=True, timeout=10) == (
            f'pen: minimum 0\n{boundary}: not enrolled\n')
        connection.execute('DELETE FROM promotion_products')
        # A cursor with a null minimum must resume after PEN, not restart the report.
        assert subprocess.check_output(minimums, text=True, timeout=10) == (
            f'BOOK: not enrolled\nPEN: not enrolled\n\n{boundary}: not enrolled\npen: not enrolled\n')
        rows, _, missing = subprocess.check_output(page, text=True, timeout=10).partition('Next: ')
        assert rows == 'BOOK: not enrolled\nPEN: not enrolled\n' and missing.strip() != zero.strip()
        assert subprocess.check_output([*page, missing.strip()], text=True, timeout=10) == (
            f'{boundary}: not enrolled\npen: not enrolled\n')
        for token in ['', 'bad!', 'MTpuOjI6NQ']:
            invalid = subprocess.run([*page, token], capture_output=True, timeout=10)
            assert invalid.returncode == 2 and not invalid.stdout and invalid.stderr == b'Invalid promotion cursor.\n'
        connection.execute('DELETE FROM promotions')

        # Split a price tie across pages. The max-length SKU anchors a forward page.
        connection.executemany(product, [('1', 250), ('01', 250), ('PAD', 250)])
        prices = {'01': 250, '1': 250, 'BOOK': 1299, 'PAD': 250, 'PEN': 250, 'pen': 10, boundary: 1}
        for flags, pages in [
            ([], [('01', '1'), ('BOOK', 'PAD'), ('PEN', boundary), ('pen',)]),
            (['--backward'], [(boundary, 'pen'), ('PAD', 'PEN'), ('1', 'BOOK'), ('01',)]),
            (['--price'], [(boundary, 'pen'), ('01', '1'), ('PAD', 'PEN'), ('BOOK',)]),
            (['--price', '--backward'], [('PEN', 'BOOK'), ('1', 'PAD'), ('pen', '01'), (boundary,)]),
        ]:
            expected = '\n'.join(''.join(f'{sku}: {prices[sku]} cents\n' for sku in page) for page in pages)
            command = [*catalog, '--', *flags] if flags else catalog
            assert subprocess.check_output(command, text=True, timeout=10) == expected

        # Insert last, but sort first by line ID, before both Q-001 entries.
        connection.execute("INSERT INTO quote_lines VALUES (-1, 'Q-009', 'PEN', 4)")
        assert subprocess.check_output(usage, text=True) == (
            '01: none\n1: none\nBOOK: Q-001 × 1\nPAD: none\n'
            'PEN: Q-009 × 4, Q-001 × 2, Q-001 × 1\n'
            f'{boundary}: Q-002 × 1\npen: Q-001 × 3\n')

        page = [*usage, '--']
        assert subprocess.check_output([*page, '--page'], text=True) == '01: none\n1: none\nAfter: 1\n'
        assert subprocess.check_output([*page, '--after', '1'], text=True) == (
            'BOOK: Q-001 × 1\nPAD: none\nAfter: PAD\n')
        assert subprocess.check_output([*page, '--before', 'PEN'], text=True) == (
            'BOOK: Q-001 × 1\nPAD: none\nBefore: BOOK\n')
        assert subprocess.check_output([*page, '--before', 'BOOK'], text=True) == '01: none\n1: none\n'
        assert subprocess.check_output([*page, '--after', boundary], text=True) == 'pen: Q-001 × 3\n'

        multi = [*usage, '--', '--multi-unit']
        connection.executemany(line, [('Q-008', 'PEN', 5), ('Q-003', 'PEN', 4)])
        assert subprocess.check_output(multi, text=True) == (
            '01: none\n1: none\nBOOK: none\nPAD: none\n'
            'PEN: Q-008 × 5, Q-009 × 4, Q-003 × 4, Q-001 × 2\n'
            f'{boundary}: none\npen: Q-001 × 3\n')
        totals = connection.execute('''
            SELECT p.sku, COUNT(l.id), COUNT(l.id) FILTER (WHERE l.quantity >= 2), SUM(l.quantity)
            FROM products p LEFT JOIN quote_lines l ON l.sku = p.sku
            GROUP BY p.sku ORDER BY p.sku
        ''').fetchall()
        assert subprocess.check_output(counts, text=True) == ''.join(
            f'{sku}: total={total}, multi-unit={multi_unit}\n' for sku, total, multi_unit, _ in totals)
        assert subprocess.check_output(units, text=True) == ''.join(
            f'{sku}: lines={total}, units={quantity if quantity is not None else "none"}\n'
            for sku, total, _, quantity in totals)
        assert subprocess.check_output(activity, text=True) == ''.join(
            f'{sku}: single={"yes" if total > multi_unit else "no"}, multi={"yes" if multi_unit else "no"}\n'
            for sku, total, multi_unit, _ in totals)

        # Two PEN lines on Q-001 have different quantities and independent discounts.
        discount = 'INSERT INTO line_discounts (line_id, cents) VALUES (?, ?)'
        connection.executemany(discount, [(2, 300), (5, 250), (2, 201)])
        rows = [json.loads(row) for row in subprocess.check_output(audit).splitlines()]
        assert [row['lineId'] for row in rows] == [3, -1, 2, 5, 6, 7, 1, 4]
        assert rows[1]['discountCents'] == 0 and rows[1]['overDiscounted'] is False
        assert rows[2] == dict(sku='PEN', quote='Q-001', lineId=2, grossCents=500,
                               discountCents=501, overDiscounted=True)
        assert rows[2]['overDiscounted'] is True and rows[3]['overDiscounted'] is False
        assert rows[3]['discountCents'] == rows[3]['grossCents'] == 250
        connection.executemany(discount, [(3, 1)] * 697)
        assert json.loads(subprocess.check_output(audit).splitlines()[0])['discountCents'] == 697
        connection.execute(discount, (5, 1))
        failed = subprocess.run(audit, capture_output=True)
        assert failed.returncode == 1 and not failed.stdout
        assert failed.stderr == b'Audit exceeds 100 products, 200 lines or 700 discounts.\n'
        connection.execute('DELETE FROM line_discounts')

        # Each SKU stays below 400. Only the combined count exceeds the cap.
        connection.execute('DELETE FROM quote_lines')
        connection.executemany(line, [('Q-010', '01', 3), ('Q-011', '1', 2)] * 200)
        full = subprocess.check_output(usage, text=True)
        assert full.count('Q-010 × 3') == full.count('Q-011 × 2') == 200
        connection.execute(line, ('Q-012', 'BOOK', 1))
        overflow = subprocess.run(usage, capture_output=True)
        assert overflow.returncode == 1 and not overflow.stdout
        assert overflow.stderr == b'Catalog exceeds 100 products or 400 quote lines.\n'
        assert subprocess.check_output(multi, text=True) == full
        connection.execute("UPDATE quote_lines SET quantity = 2 WHERE sku = 'BOOK'")
        matched = subprocess.run(multi, capture_output=True)
        assert matched.returncode == 1 and not matched.stdout and matched.stderr == overflow.stderr

        # Two visible products plus 998 lines fill the scope. BOOK is lookahead only.
        connection.executemany(line, [('Q-013', '01', 4), ('Q-014', '1', 5)] * 299)
        assert subprocess.check_output([*skus, 'Q-010', 'Q-011', 'Q-013', 'Q-014']) == b'01\n1\n'
        assert subprocess.check_output([*quoted_prices, 'Q-010', 'Q-011', 'Q-013', 'Q-014'], timeout=10) == (
            b'01: 250 cents\n1: 250 cents\n')
        first = subprocess.check_output([*page, '--page'], text=True)
        assert first.count(' × ') == 998 and first.endswith('After: 1\n') and 'Q-012' not in first
        assert subprocess.check_output([*page, '--after', '1'], text=True) == (
            'BOOK: Q-012 × 2\nPAD: none\nAfter: PAD\n')
        connection.execute(line, ('Q-015', '01', 1))
        over_page = subprocess.run([*page, '--page'], capture_output=True)
        assert over_page.returncode == 1 and not over_page.stdout
        assert over_page.stderr == b'Page exceeds 998 quote lines.\n'

        # The 1,000 underlying lines do not consume the 100-product result budget.
        connection.executemany(product, [(f'EXTRA-{i}', 1) for i in range(93)])
        summary = subprocess.check_output(counts, text=True).splitlines()
        assert len(summary) == 100 and summary[0] == '01: total=500, multi-unit=499'
        quantities = subprocess.check_output(units, text=True).splitlines()
        assert len(quantities) == 100 and quantities[0] == '01: lines=500, units=1797'
        connection.execute(product, ('ONE-MORE', 1))
        for command in (counts, units, activity):
            failed = subprocess.run(command, capture_output=True)
            assert failed.returncode == 1 and not failed.stdout and failed.stderr == b'Catalog exceeds 100 products.\n'

        # Of 101 products, only matches consume the limit. Break ties by line count, then SKU.
        connection.execute('DELETE FROM quote_lines')
        connection.execute(line, ('Q-016', 'BOOK', 1))
        assert subprocess.check_output(demand) == b'No products with at least two quoted units.\n'
        connection.executemany(line, [('Q-017', '1', 2), ('Q-018', '01', 2), ('Q-019', 'PAD', 1),
                                      ('Q-020', 'PAD', 1), ('Q-021', 'pen', 3)])
        ranked = connection.execute('''
            SELECT p.sku, COUNT(l.id), SUM(l.quantity)
            FROM products p LEFT JOIN quote_lines l ON l.sku = p.sku
            GROUP BY p.sku HAVING SUM(l.quantity) >= 2
            ORDER BY SUM(l.quantity) DESC, COUNT(l.id) DESC, p.sku
        ''')
        assert subprocess.check_output(demand, text=True) == ''.join(
            f'{sku}: lines={n}, units={qty}\n' for sku, n, qty in ranked)
        connection.execute("INSERT INTO quote_lines (quote_number, sku, quantity) SELECT 'Q-022', sku, 2 FROM products")
        excess = subprocess.run([*skus, 'Q-022'], capture_output=True)
        assert excess.returncode == 1 and not excess.stdout and excess.stderr == b'More than 100 distinct SKUs.\n'
        failed = subprocess.run(demand, capture_output=True)
        assert failed.returncode == 1 and not failed.stdout and failed.stderr == b'Catalog exceeds 100 products.\n'

        promotions = ['./build/catalog-promotions', *usage[1:]]
        coverage = [*promotions, '--', '--coverage']
        thresholds = [*promotions, '--', '--thresholds']

        def check_thresholds(price, quantity):
            rows = connection.execute('''
                SELECT p.code, COUNT(*) FILTER (WHERE m.minimum_quantity <= :qty),
                       MIN(m.minimum_quantity) FILTER (WHERE m.minimum_quantity > :qty)
                FROM promotions p LEFT JOIN (promotion_products m JOIN products i ON i.sku = m.sku)
                  ON m.promotion_id = p.id AND i.unit_cents <= :price AND m.minimum_quantity BETWEEN 1 AND 1000000
                GROUP BY p.code ORDER BY p.code
            ''', {'price': price, 'qty': quantity})
            expected = ''.join(f'{code}: eligible={count}, next quantity={minimum or "none"}\n'
                               for code, count, minimum in rows)
            assert subprocess.check_output([*thresholds, str(price), str(quantity)], text=True) == (
                expected or 'No promotions.\n')

        check_thresholds(250, 2)
        assert subprocess.check_output(promotions) == b'No promotions.\n'
        assert subprocess.check_output([*coverage, '250', '2']) == b'With eligible products: 0\nWithout eligible products: 0\n'
        connection.execute("INSERT INTO promotions VALUES (7, 'WELCOME'), (2, 'STUDY'), (9, 'NEW')")
        membership = 'INSERT INTO promotion_products (promotion_id, sku) VALUES (?, ?)'
        connection.executemany(membership, [(7, 'pen'), (7, 'PEN'), (2, 'BOOK'),
                                            (7, '1'), (7, '01'), (7, boundary)])
        change = ['./build/promotion-membership', f'--allow-sqlite-write=catalog={db}', '--']
        attach = [*change, 'attach', '2', 'PEN', '3']
        set_minimum = [*change, 'set-minimum', '2', 'PEN']
        detach = [*change, 'detach', '2', 'PEN']
        snapshot = 'SELECT promotion_id, sku, minimum_quantity FROM promotion_products ORDER BY promotion_id, sku'
        original = connection.execute(snapshot).fetchall()
        assert subprocess.check_output(attach) == b'Memberships changed: 1\n'
        for args in [('2', 'PEN'), ('2', 'MISSING'), ('99', 'PEN')]:
            conflict = subprocess.run([*change, 'attach', *args, '4'], capture_output=True)
            assert conflict.returncode == 1 and not conflict.stdout
            assert conflict.stderr == b'Check the promotion, product and existing membership.\n'
        for args in [('detach', '2'), ('detach', '2', 'PEN', '3'), ('detach', '2', boundary + 'x'),
                     ('set-minimum', '2', 'PEN'), ('set-minimum', '2', 'PEN', '0'), ('unknown', '2', 'PEN', '4'),
                     ('attach', '2', 'PEN', '0'), ('attach', '2', 'PEN', '1000001')]:
            invalid = subprocess.run([*change, *args], capture_output=True)
            assert invalid.returncode == 2 and not invalid.stdout
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        assert subprocess.check_output([*set_minimum, '5']) == b'Memberships matched: 1\n'
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 5)])
        assert subprocess.check_output([*set_minimum, '5']) == b'Memberships matched: 1\n'
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 5)])
        assert subprocess.check_output(detach) == b'Memberships changed: 1\n'
        assert subprocess.check_output(detach) == b'Memberships changed: 0\n'
        assert subprocess.check_output([*set_minimum, '5']) == b'Memberships matched: 0\n'
        assert connection.execute(snapshot).fetchall() == original
        assert subprocess.check_output(attach) == b'Memberships changed: 1\n'
        sync = ['./build/sync-promotion', change[1], '--allow-sqlite-transaction-read=catalog', '--']
        study = [*sync, '2']
        # The existing WELCOME membership uses exactly 32 decoded UTF-8 bytes.
        for escaped in (False, True):
            selected = json.dumps([boundary], ensure_ascii=escaped)
            guard = [*sync, '7', selected, '--toggle', '--expected-attached']
            assert subprocess.check_output([*guard, selected]) == b'Attached: 0\nDetached: 1\n'
            assert subprocess.check_output([*guard, '[]']) == b'Attached: 1\nDetached: 0\n'
            for bad in ('', boundary + 'x'):
                invalid = json.dumps([boundary, bad], ensure_ascii=escaped)
                for args in ([*sync, '7', invalid], [*guard, invalid]):
                    rejected = subprocess.run(args, capture_output=True)
                    assert rejected.returncode == 1 and not rejected.stdout
                    assert b'1 to 32 UTF-8 bytes' in rejected.stderr
                    assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
            payload = json.dumps([{'sku': boundary, 'minimum': 1}], ensure_ascii=escaped)
            assert subprocess.check_output([*sync, '7', payload, '--upsert-minimums']) == (
                b'Attached: 0\nMatched: 1\nDetached: 0\n')
            oversized = json.dumps([{'sku': 'PEN', 'minimum': 4}, {'sku': boundary + 'x', 'minimum': 1}],
                                   ensure_ascii=escaped)
            invalid = subprocess.run([*sync, '7', oversized, '--replace-minimums'], capture_output=True)
            assert invalid.returncode == 2 and not invalid.stdout and b'32 UTF-8 bytes' in invalid.stderr
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        for grant in sync[1:3]:
            denied = subprocess.run([sync[0], grant, '--', '2', '["PEN","BOOK"]'], capture_output=True)
            assert denied.returncode == 2 and not denied.stdout
        for targets in [[], [1], ['PEN'] * 101, [boundary + 'x', 1], [boundary + 'x'] * 101]:
            invalid = subprocess.run([*study, json.dumps(targets)], capture_output=True)
            assert invalid.returncode == 2 and not invalid.stdout
        # A final non-string still wins over 99 oversized keys in either array.
        mixed_keys = json.dumps([boundary + 'x'] * 99 + [None])
        for args in ([mixed_keys], ['["PAD"]', '--toggle', '--expected-attached', mixed_keys]):
            invalid = subprocess.run([*study, *args], capture_output=True)
            assert invalid.returncode == 2 and not invalid.stdout
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        for targets in [['PEN', 'PEN'], ['PAD', 'MISSING'], [''], [boundary + 'x']]:
            rejected = subprocess.run([*study, json.dumps(targets)], capture_output=True)
            assert rejected.returncode == 1 and not rejected.stdout
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        # Keep PEN's custom minimum, drop BOOK and use the default for both new links.
        assert subprocess.check_output([*study, '["PEN","pen","PAD"]']) == b'Attached: 2\nDetached: 1\n'
        assert subprocess.check_output([*study, '["PAD","PEN","pen"]']) == b'Attached: 0\nDetached: 0\n'
        others = [row for row in original if row[0] != 2]
        assert connection.execute(snapshot).fetchall() == [(2, 'PAD', 1), (2, 'PEN', 3), (2, 'pen', 1)] + others
        assert subprocess.check_output([*study, '["PEN","BOOK"]']) == b'Attached: 1\nDetached: 2\n'
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        # Add PAD while retaining PEN's minimum and the omitted BOOK membership.
        for targets in ['[]', '["PAD","PAD"]', '["PAD","MISSING"]']:
            rejected = subprocess.run([*study, targets, '--add-only'], capture_output=True)
            assert rejected.returncode != 0 and not rejected.stdout
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        typo = subprocess.run([*study, '["PAD"]', '--add'], capture_output=True)
        assert typo.returncode == 2 and not typo.stdout
        assert subprocess.check_output([*study, '["PEN","PAD"]', '--add-only']) == b'Attached: 1\nDetached: 0\n'
        assert subprocess.check_output([*study, '["PAD","PEN"]', '--add-only']) == b'Attached: 0\nDetached: 0\n'
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3), (2, 'PAD', 1)])
        assert subprocess.check_output([*change, 'detach', '2', 'PAD']) == b'Memberships changed: 1\n'

        # A missing or malformed expectation must never mean "none attached".
        for suffix in [[], ['--expected-attached'], ['--expected-attached', 'null'], ['--expected-attached', '[1]']]:
            invalid = subprocess.run([*study, '["PAD"]', '--toggle', *suffix], capture_output=True)
            assert invalid.returncode == 2 and not invalid.stdout
        toggle = [*study, '["PEN","PAD"]', '--toggle', '--expected-attached']
        for expected in ['[]', '["BOOK"]', '["PEN","PEN"]', json.dumps(['PEN'] * 101)]:
            rejected = subprocess.run([*toggle, expected], capture_output=True)
            assert rejected.returncode == 1 and not rejected.stdout
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        request = [*toggle, '["PEN"]']
        assert subprocess.check_output(request) == b'Attached: 1\nDetached: 1\n'
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PAD', 1)])
        replay = subprocess.run(request, capture_output=True)
        assert replay.returncode == 1 and not replay.stdout and b'Toggle rejected' in replay.stderr
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PAD', 1)])
        # Reattaching uses the default, not PEN's discarded three-unit minimum.
        assert subprocess.check_output([*study, '["PEN"]', '--toggle', '--expected-attached', '[]']) == (
            b'Attached: 1\nDetached: 0\n')
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PAD', 1), (2, 'PEN', 1)])
        assert subprocess.check_output([*set_minimum, '3']) == b'Memberships matched: 1\n'
        assert subprocess.check_output([*change, 'detach', '2', 'PAD']) == b'Memberships changed: 1\n'

        # The same minimum applies to new and retained links. Only replacement drops omissions.
        for mode in ('--upsert-minimum', '--replace-minimum'):
            for value in ('0', '1000001', '1.5'):
                invalid = subprocess.run([*study, '["PEN"]', mode, value], capture_output=True)
                assert invalid.returncode == 2 and not invalid.stdout
            failed = subprocess.run([*study, '["PEN","MISSING"]', mode, '6'], capture_output=True)
            assert failed.returncode == 1 and not failed.stdout
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PEN', 3)])
        partial = [*study, '["PEN","PAD"]', '--upsert-minimum', '5']
        assert subprocess.check_output(partial) == b'Attached: 1\nMatched: 1\nDetached: 0\n'
        assert subprocess.check_output(partial) == b'Attached: 0\nMatched: 2\nDetached: 0\n'
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PAD', 5), (2, 'PEN', 5)])
        replace = [*study, '["PEN","pen"]', '--replace-minimum', '3']
        assert subprocess.check_output(replace) == b'Attached: 1\nMatched: 1\nDetached: 2\n'
        assert subprocess.check_output(replace) == b'Attached: 0\nMatched: 2\nDetached: 0\n'
        assert connection.execute(snapshot).fetchall() == [(2, 'PEN', 3), (2, 'pen', 3)] + others
        assert subprocess.check_output([*study, '["PEN","BOOK"]']) == b'Attached: 1\nDetached: 1\n'

        # Distinct payloads must follow their SKU, not the input or database sort position.
        partial = [*study, '[{"sku":"PEN","minimum":7},{"sku":"PAD","minimum":2}]', '--upsert-minimums']
        assert subprocess.check_output(partial) == b'Attached: 1\nMatched: 1\nDetached: 0\n'
        assert subprocess.check_output(partial) == b'Attached: 0\nMatched: 2\nDetached: 0\n'
        assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PAD', 2), (2, 'PEN', 7)])
        mixed = json.dumps([{'sku': '', 'minimum': 2}, {'sku': 'PEN', 'minimum': 4},
                            {'sku': '', 'minimum': False}, {'sku': 'PAD'}, {'sku': '', 'minimum': 3}])
        for mode in ('--upsert-minimums', '--replace-minimums'):
            failed = subprocess.run([*study, mixed, mode], capture_output=True)
            assert failed.returncode == 2 and not failed.stdout
            assert failed.stderr.splitlines()[:4] == [
                b'ProductError::EmptySku at /0/sku', b'Wrong type at /2/minimum',
                b'Missing field at /3/minimum', b'ProductError::EmptySku at /4/sku']
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PAD', 2), (2, 'PEN', 7)])
        for payload, status in [('[{"sku":"PEN","minimum":0}]', 2),
                                ('[{"sku":"","minimum":1}]', 1),
                                ('[{"sku":"PEN","minimum":1},{"sku":"PEN","minimum":4}]', 1)]:
            failed = subprocess.run([*study, payload, '--replace-minimums'], capture_output=True)
            assert failed.returncode == status and not failed.stdout
            assert connection.execute(snapshot).fetchall() == sorted(original + [(2, 'PAD', 2), (2, 'PEN', 7)])
        replace = [*study, '[{"sku":"pen","minimum":8},{"sku":"PEN","minimum":3}]', '--replace-minimums']
        assert subprocess.check_output(replace) == b'Attached: 1\nMatched: 1\nDetached: 2\n'
        assert subprocess.check_output(replace) == b'Attached: 0\nMatched: 2\nDetached: 0\n'
        assert connection.execute(snapshot).fetchall() == [(2, 'PEN', 3), (2, 'pen', 8)] + others
        assert subprocess.check_output([*study, '["PEN","BOOK"]']) == b'Attached: 1\nDetached: 1\n'
        memberships = connection.execute('''
            SELECT p.code, i.sku FROM promotions p
            LEFT JOIN promotion_products m ON m.promotion_id = p.id
            LEFT JOIN products i ON i.sku = m.sku ORDER BY p.code, i.sku
        ''')
        assert subprocess.check_output(promotions, text=True) == promotion_report(memberships)

        eligible = [*promotions, '--', '--eligible']
        matching = [*promotions, '--', '--matching']
        requirements = [*promotions, '--', '--requirements']
        connection.execute("UPDATE promotion_products SET minimum_quantity = 2 WHERE sku = '01'")
        connection.execute("UPDATE promotion_products SET minimum_quantity = 0 WHERE sku = 'pen'")
        for price, quantity in [(0, 2), (249, 2), (250, 1), (250, 2), (250, 3), (1299, 3)]:
            check_thresholds(price, quantity)
            assignments = connection.execute('''
                SELECT p.code, i.sku, m.minimum_quantity FROM promotions p
                LEFT JOIN (promotion_products m JOIN products i ON m.sku = i.sku)
                  ON m.promotion_id = p.id AND i.unit_cents <= ? AND m.minimum_quantity BETWEEN 1 AND ?
                ORDER BY p.code, i.unit_cents, m.minimum_quantity, i.sku
            ''', (price, quantity)).fetchall()
            details = promotion_report((code, f'{sku} (min {minimum})')
                                       for code, sku, minimum in assignments if sku is not None)
            assert subprocess.check_output([*requirements, str(price), str(quantity)], text=True) == (
                details or 'No matching promotions.\n')
            matches = [(code, sku) for code, sku, minimum in assignments]
            output = subprocess.check_output([*eligible, str(price), str(quantity)], text=True)
            assert output == promotion_report(matches)
            expected = promotion_report((code, sku) for code, sku in matches if sku is not None)
            assert subprocess.check_output([*matching, str(price), str(quantity)], text=True) == (
                expected or 'No matching promotions.\n')
            included = {code for code, sku in matches if sku is not None}
            excluded = {code for code, sku in matches if sku is None}
            assert subprocess.check_output([*coverage, str(price), str(quantity)], text=True) == (
                f'With eligible products: {len(included)}\nWithout eligible products: {len(excluded)}\n')

        # NEW has a dangling SKU. STUDY has a cheap product and a low minimum on different rows.
        with closing(sqlite3.connect(db, isolation_level=None)) as damaged:
            damaged.execute('PRAGMA foreign_keys=OFF')
            damaged.execute(membership, (9, 'MISSING'))
        assert subprocess.check_output([*coverage, '250', '2']) == b'With eligible products: 1\nWithout eligible products: 2\n'
        failed = subprocess.run([*eligible, '250', '2'], capture_output=True)
        assert failed.returncode == 1 and not failed.stdout and failed.stderr == b'Could not read promotions.\n'
        welcome = f'WELCOME: {boundary}, 1, PEN, 01\n'
        assert subprocess.check_output([*matching, '250', '2'], text=True) == welcome
        # Once NEW qualifies, its missing product must fail the entire load unless filtered out.
        connection.execute(membership, (9, 'PEN'))
        check_thresholds(250, 2)
        # NEW is only the lookahead on the first page. Its broken assignment fails the next page.
        page = [*requirements, '250', '3']
        first = f'2 STUDY: PEN (min 3)\n7 WELCOME: {boundary} (min 1), 1 (min 1), PEN (min 1), 01 (min 2)\n'
        assert subprocess.check_output([*page, '--page'], text=True) == first + 'After: 7\n'
        broken = subprocess.run([*page, '--after', '7'], capture_output=True)
        assert broken.returncode == 1 and not broken.stdout and broken.stderr == failed.stderr
        mixed = subprocess.run([*matching, '250', '2'], capture_output=True)
        assert mixed.returncode == 1 and not mixed.stdout and mixed.stderr == failed.stderr
        connection.execute("UPDATE promotion_products SET minimum_quantity = 3 WHERE sku = 'MISSING'")
        check_thresholds(250, 2)
        assert subprocess.check_output([*matching, '250', '2'], text=True) == 'NEW: PEN\n' + welcome
        connection.execute("DELETE FROM promotion_products WHERE sku = 'MISSING'")
        assert subprocess.check_output([*page, '--after', '7'], text=True) == '9 NEW: PEN (min 1)\n'
        assert subprocess.check_output([*page, '--before', '9'], text=True) == first
        assert subprocess.check_output([*requirements, '250', '2', '--page'], text=True) == (
            first.split('\n', 1)[1] + '9 NEW: PEN (min 1)\n')
        for args in [('--before',), ('--after', 'x'), ('--before', '0'), ('--page', '7')]:
            invalid = subprocess.run([*page, *args], capture_output=True)
            assert invalid.returncode == 2 and not invalid.stdout
        for args in [('250',), ('-1', '1'), ('250', '0'), ('250', '1.5')]:
            invalid = subprocess.run([*eligible, *args], capture_output=True)
            assert invalid.returncode == 2 and not invalid.stdout

        # Four promotions share the same 100 products. Each pair counts separately.
        connection.execute('DELETE FROM promotion_products')
        connection.execute("INSERT INTO promotions VALUES (5, 'MEMBER')")
        connection.execute('''
            INSERT INTO promotion_products (promotion_id, sku) SELECT p.id, i.sku
            FROM promotions p CROSS JOIN products i WHERE i.sku != 'ONE-MORE'
        ''')
        shared = ', '.join(sku for sku, in connection.execute(
            "SELECT sku FROM products WHERE sku != 'ONE-MORE' ORDER BY sku"))
        assert subprocess.check_output(promotions, text=True) == ''.join(
            f'{code}: {shared}\n' for code in ('MEMBER', 'NEW', 'STUDY', 'WELCOME'))
        connection.execute(membership, (5, 'ONE-MORE'))
        before_sync = connection.execute(snapshot).fetchall()
        too_many = subprocess.run([*sync, '5', '["PEN"]'], capture_output=True)
        assert too_many.returncode == 1 and not too_many.stdout
        assert too_many.stderr == b'Promotion exceeds 100 current products.\n'
        assert connection.execute(snapshot).fetchall() == before_sync
        complete = [sku for promo, sku, minimum in before_sync if promo == 2]
        assert subprocess.check_output([*study, json.dumps(complete)]) == b'Attached: 0\nDetached: 0\n'
        page = [*requirements, '1299', '1']
        overflow = subprocess.run([*page, '--page'], capture_output=True)
        assert overflow.returncode == 1 and not overflow.stdout and overflow.stderr == b'Page exceeds 200 memberships.\n'
        failed = subprocess.run(promotions, capture_output=True)
        assert failed.returncode == 1 and not failed.stdout
        assert failed.stderr == b'Catalog exceeds 100 promotions or 400 memberships.\n'
        connection.execute("UPDATE promotion_products SET minimum_quantity = 2 WHERE sku = 'ONE-MORE'")
        products = ', '.join(f'{sku} (min 1)' for sku, in connection.execute(
            "SELECT sku FROM products WHERE sku != 'ONE-MORE' ORDER BY unit_cents, sku"))
        assert subprocess.check_output([*page, '--page'], text=True) == (
            f'2 STUDY: {products}\n5 MEMBER: {products}\nAfter: 5\n')
        assert subprocess.check_output([*page, '--before', '9'], text=True) == (
            f'5 MEMBER: {products}\n7 WELCOME: {products}\nBefore: 5\n')
        matches = connection.execute('''
            SELECT p.code, i.sku FROM promotions p CROSS JOIN products i
            WHERE i.sku != 'ONE-MORE' ORDER BY p.code, i.unit_cents, i.sku
        ''')
        expected = promotion_report(matches)
        for command in (eligible, matching):
            assert subprocess.check_output([*command, '1299', '1'], text=True) == expected
            overflow = subprocess.run([*command, '1299', '2'], capture_output=True)
            assert overflow.returncode == 1 and not overflow.stdout and overflow.stderr == failed.stderr
        assert subprocess.check_output([*coverage, '1299', '2']) == b'With eligible products: 4\nWithout eligible products: 0\n'
        check_thresholds(1299, 2)
        connection.execute("UPDATE promotion_products SET minimum_quantity = 4 WHERE promotion_id = 5 AND sku = 'PEN'")
        check_thresholds(1299, 1)
        connection.execute("UPDATE promotion_products SET minimum_quantity = 1000000 WHERE sku = 'ONE-MORE'")
        check_thresholds(1299, 999999)
        connection.execute("UPDATE promotion_products SET minimum_quantity = 1000001 WHERE sku = 'ONE-MORE'")
        check_thresholds(1299, 999999)
        replacement = [f'NEW-{i:02}' for i in range(100)]
        connection.executemany(product, [(sku, 250) for sku in replacement])
        # The additive path checks requested pairs only, even above the full-sync limit.
        assert subprocess.check_output([*sync, '5', json.dumps(replacement), '--add-only']) == b'Attached: 100\nDetached: 0\n'
        assert subprocess.check_output([*sync, '5', '["NEW-99","PEN"]', '--add-only']) == b'Attached: 0\nDetached: 0\n'
        assert connection.execute('SELECT COUNT(*) FROM promotion_products WHERE promotion_id = 5').fetchone() == (201,)
        assert subprocess.check_output([*study, json.dumps(replacement)]) == b'Attached: 100\nDetached: 100\n'
        assert [row for row in connection.execute(snapshot) if row[0] == 2] == [(2, sku, 1) for sku in replacement]
        # A missing final SKU must roll back the earlier batch and any replacement deletes.
        entries = [{'sku': sku, 'minimum': i + 2} for i, sku in enumerate(replacement)]
        before_batch = connection.execute(snapshot).fetchall()
        bad_batch = json.dumps(entries[:-1] + [{'sku': 'MISSING', 'minimum': 1}])
        for mode in ('--replace-minimums', '--upsert-minimums'):
            failed = subprocess.run([*study, bad_batch, mode], capture_output=True)
            assert failed.returncode == 1 and not failed.stdout
            assert connection.execute(snapshot).fetchall() == before_batch
        assert subprocess.check_output([*study, json.dumps(entries), '--replace-minimums']) == (
            b'Attached: 0\nMatched: 100\nDetached: 0\n')
        assert [row for row in connection.execute(snapshot) if row[0] == 2] == [
            (2, sku, i + 2) for i, sku in enumerate(replacement)]
        connection.executemany('INSERT INTO promotions (code) VALUES (?)', [(f'EXTRA{i}',) for i in range(97)])
        overflow = subprocess.run([*thresholds, '250', '2'], capture_output=True)
        assert overflow.returncode == 1 and not overflow.stdout and overflow.stderr == b'Catalog exceeds 100 promotions.\n'
