import sqlite3
import subprocess
import tempfile
from payment_fixture import connect, create_payments


def check_pages(command, expected):
    for direction in ('after', 'before'):
        remaining = list(expected)
        position = []
        while remaining:
            lines = subprocess.check_output([*command, direction, *position], text=True, timeout=5).splitlines()
            window = slice(0, 2) if direction == 'after' else slice(-2, None)
            assert lines[:2] == remaining[window], lines
            del remaining[window]
            if remaining:
                assert len(lines) == 3 and lines[2].startswith(direction + ': '), lines
                position = [lines[2].split(': ', 1)[1]]
            else:
                assert len(lines) <= 2, lines
    return position[0]


with tempfile.TemporaryDirectory(dir='build') as directory:
    db = create_payments(directory, 'PAY-001')
    writer = f'--allow-sqlite-write=payments={db}'
    reader = '--allow-sqlite-transaction-read=payments'
    command = ['./build/record-payment', writer, reader]
    payout = ['./build/record-payout', writer, reader, '--']
    timed = [*command, '--', '--paid-at', '2024-03-01T00:15:00.123456+01:00']
    live = f'--allow-sqlite-live-read=payments={db}'
    scope = '--allow-sqlite-read-scope=payments'
    payouts = ['./build/payout-report', live, scope, '--']
    assert subprocess.check_output(payouts) == b'No payouts.\n'
    outstanding = ['./build/outstanding', live]
    report = ['./build/payment-report', live, scope]
    deliveries = ['./build/deliveries', live, scope]
    latest = [*deliveries, '--', '--latest']
    signatures = [*deliveries, '--', '--signatures']
    delivery_insert = 'INSERT INTO deliveries (id, invoice_id, billing_id, shipping_id) VALUES '
    with connect(db) as connection:
        assert subprocess.check_output(deliveries) == b'No deliveries.\n'
        connection.execute("INSERT INTO addresses VALUES (1, 'Office'), (2, 'Depot')")
        connection.execute(delivery_insert + '(4, 17, 1, NULL)')
        pickup = b'Delivery 4 (invoice 17): bill to Office, pickup\n'
        assert subprocess.check_output(deliveries) == pickup
        assert subprocess.check_output(latest) == b'INV-001: delivery 4, pickup\nINV-002: no delivery\n'
        connection.execute(delivery_insert + '(3, 42, 1, 2), (5, 17, 2, 1), (6, 42, 1, 1)')
        connection.execute('UPDATE deliveries SET signature_required = 1, signature_received = 0 WHERE id = 3')
        connection.execute('UPDATE deliveries SET signature_required = 1, signature_received = 1 WHERE id = 5')
        assert subprocess.check_output(signatures) == (
            b'Delivery 3: required, not received\nDelivery 4: optional, unrecorded\n'
            b'Delivery 5: required, received\nDelivery 6: optional, unrecorded\n')
        for field in ('signature_required', 'signature_received'):
            for invalid in ['1', 1.0, -1, 2, b'\x01']:
                try:
                    connection.execute(f'UPDATE deliveries SET {field} = ? WHERE id = 4', (invalid,))
                except sqlite3.IntegrityError:
                    continue
                raise AssertionError((field, invalid))
        assert subprocess.check_output(deliveries) == (
            b'Delivery 3 (invoice 42): bill to Office, ship to Depot\n' + pickup +
            b'Delivery 5 (invoice 17): bill to Depot, ship to Office\n'
            b'Delivery 6 (invoice 42): bill to Office, ship to Office\n')
        count = [*deliveries, '--', '--billed-not-shipped']
        assert subprocess.check_output([*count, 'Office']) == b'Deliveries: 2\n'
        assert subprocess.check_output([*count, 'Depot']) == b'Deliveries: 1\n'
        assert subprocess.check_output([*count, 'office']) == b'Deliveries: 0\n'
        missing_label = subprocess.run(count, capture_output=True)
        assert missing_label.returncode == 2 and not missing_label.stdout
        # A different shipping address with the same label still excludes delivery 6.
        connection.execute("INSERT INTO addresses VALUES (3, 'Office')")
        connection.execute('UPDATE deliveries SET shipping_id = 3 WHERE id = 6')
        assert subprocess.check_output([*count, 'Office']) == b'Deliveries: 2\n'
        connection.executemany(delivery_insert + '(?, 17, 1, 2)', [(i,) for i in range(7, 103)])
        assert len(subprocess.check_output(deliveries).splitlines()) == 100
        connection.execute(delivery_insert + '(103, 42, 2, NULL)')
        # The latest pickup must not inherit delivery 6's shipping address.
        assert subprocess.check_output(latest) == (
            b'INV-001: delivery 102, ship to address 2\nINV-002: delivery 103, pickup\n')
        failed = subprocess.run(deliveries, capture_output=True)
        assert failed.returncode == 1 and not failed.stdout and failed.stderr == b'Report exceeds 100 deliveries.\n'
        assert subprocess.check_output([*count, 'Office']) == b'Deliveries: 98\n'

        # Filter before the limit. Two different shipping addresses share the label.
        ship = [*deliveries, '--', '--ship-to']
        assert subprocess.check_output([*ship, 'Office']) == (
            b'{"deliveryId":5,"invoiceId":17,"addressId":1,"label":"Office"}\n'
            b'{"deliveryId":6,"invoiceId":42,"addressId":3,"label":"Office"}\n')
        assert subprocess.check_output([*ship, 'office']) == b''
        connection.executemany(delivery_insert + '(?, 42, 1, 2)', [(104,), (105,), (106,)])
        depot = [*ship, 'Depot']
        assert len(subprocess.check_output(depot).splitlines()) == 100
        connection.execute(delivery_insert + '(107, 17, 1, 2)')
        overflow = subprocess.run(depot, capture_output=True)
        assert overflow.returncode == 1 and not overflow.stdout
        assert overflow.stderr == b'Could not read shipments (limit: 100 matches).\n'

        for statement in (
            'UPDATE deliveries SET signature_required = NULL WHERE id = 4',
            "INSERT INTO invoices (number, paid) VALUES ('INV-001', 1)",
            'UPDATE invoices SET paid = -1 WHERE id = 17',
            'UPDATE invoices SET paid = 2 WHERE id = 17',
            'UPDATE invoices SET paid = 0.5 WHERE id = 17',
            "INSERT INTO receipts (reference, invoice_id) VALUES ('ORPHAN', 99)",
            "INSERT INTO receipts (reference, invoice_id, source) VALUES ('NO-SOURCE', 17, NULL)",
            'DELETE FROM invoices WHERE id = 42',
        ):
            try:
                connection.execute(statement)
            except sqlite3.IntegrityError:
                continue
            raise AssertionError(statement)

        connection.execute('BEGIN IMMEDIATE')
        connection.execute("UPDATE invoices SET paid = 1 WHERE number = 'INV-001'")
        connection.execute("INSERT INTO receipts (reference, invoice_id) VALUES ('PAY-PENDING', 17)")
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

    invalid = subprocess.run([*command, '--', '--paid-at', '2024-03-01T00:15:00'], capture_output=True)
    assert invalid.returncode == 2 and not invalid.stdout
    conflict = subprocess.run(timed, capture_output=True)
    assert conflict.returncode == 1 and not conflict.stdout
    assert conflict.stderr == b'Receipt conflict. Payment rolled back.\n'
    with connect(db) as connection:
        assert connection.execute('SELECT id, number, paid, paid_at FROM invoices ORDER BY number').fetchall() == [
            (17, 'INV-001', 0, None), (42, 'INV-002', 1, None)]
        assert connection.execute('SELECT * FROM receipts').fetchall() == [('PAY-001', 42, 'import')]
        connection.execute("UPDATE receipts SET reference = 'PAY-002' WHERE invoice_id = 42")
        connection.execute("INSERT INTO receipts (reference, invoice_id) VALUES ('PAY-OLD', 17)")

    # The new receipt would be the second for this invoice, exceeding maxRows: 1.
    overflow = subprocess.run(timed, capture_output=True)
    assert overflow.returncode == 1 and not overflow.stdout
    assert overflow.stderr == b'Could not read payment. Payment rolled back.\n'
    with connect(db) as connection:
        assert connection.execute("SELECT paid, paid_at FROM invoices WHERE number = 'INV-001'").fetchone() == (0, None)
        assert connection.execute('SELECT * FROM receipts ORDER BY reference').fetchall() == [
            ('PAY-002', 42, 'import'), ('PAY-OLD', 17, 'unspecified')]
        connection.executescript("DELETE FROM receipts WHERE reference = 'PAY-OLD';")

    for grants in ([writer], [reader], [writer, '--allow-sqlite-transaction-read=drafts'],
                   [writer, f'--allow-sqlite-read=payments={db}']):
        denied = subprocess.run([command[0], *grants], capture_output=True)
        assert denied.returncode == 2 and not denied.stdout

    amounts = '{"gross":"19.9","fee":"0.310"}'
    unpaid = subprocess.run([*payout, 'INV-001', amounts], capture_output=True)
    assert unpaid.returncode == 1 and not unpaid.stdout and unpaid.stderr == b'Expected a paid invoice.\n'
    success = subprocess.run(timed, capture_output=True, check=True)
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
    with connect(db) as connection:
        # The processor offset puts this payment on February 29 at 23:15:00.123456 UTC.
        assert connection.execute('SELECT id, number, paid, paid_at FROM invoices ORDER BY number').fetchall() == [
            (17, 'INV-001', 1, 1_709_248_500_123_456), (42, 'INV-002', 1, None)]
        assert connection.execute('SELECT * FROM receipts ORDER BY reference').fetchall() == [
            ('PAY-001', 17, 'unspecified'), ('PAY-002', 42, 'import')]

        # Each invalid attempt targets a paid invoice with no existing payout.
        for payload in ('{"gross":"19.905","fee":"0"}', '{"gross":"19.90","fee":"0.001"}',
                        '{"gross":"10000000000.00","fee":"0"}'):
            rejected = subprocess.run([*payout, 'INV-001', payload], capture_output=True)
            assert rejected.returncode == 1 and not rejected.stdout and b'decimal(12,2)' in rejected.stderr
        assert connection.execute('SELECT count(*) FROM payouts').fetchone() == (0,)
        assert subprocess.check_output([*payout, 'INV-001', amounts]) == b'Gross: 19.90, fee: 0.31, net: 19.59\n'
        maximum = '{"gross":"9999999999.99","fee":"0"}'
        assert subprocess.check_output([*payout, 'INV-002', maximum]) == (
            b'Gross: 9999999999.99, fee: 0.00, net: 9999999999.99\n')
        duplicate = subprocess.run([*payout, 'INV-001', maximum], capture_output=True)
        assert duplicate.returncode == 1 and not duplicate.stdout
        assert connection.execute('SELECT invoice_id, gross, fee FROM payouts ORDER BY invoice_id').fetchall() == [
            (17, 1990, 31), (42, 999_999_999_999, 0)]

        connection.execute("INSERT INTO receipts (reference, invoice_id) VALUES ('PAY-003', 17), ('PAY-000', 17)")
        ordered = subprocess.run(report, capture_output=True, check=True)
        assert ordered.stdout == b'INV-001: paid\nReceipts: PAY-000, PAY-001, PAY-003\n' and not ordered.stderr

        imported = [*report, '--', 'import']
        assert subprocess.check_output(imported) == b'INV-001: paid\nReceipts: none\n'
        connection.execute("UPDATE receipts SET source = 'import' WHERE reference IN ('PAY-003', 'PAY-000')")
        assert subprocess.check_output(imported) == b'INV-001: paid\nReceipts: PAY-000, PAY-003\n'
        excess = subprocess.run([*imported, 'bank'], capture_output=True)
        assert excess.returncode == 2 and not excess.stdout
        assert excess.stderr == b'Specify at most one receipt source.\n'

        # The first 25-row page ends at ID zero. Paid IDs 17 and 42 fall on the next page.
        numbers = [f'INV-{n:03}' for n in range(199, 99, -1)]
        connection.executemany('INSERT INTO invoices (id, number, paid) VALUES (?, ?, 0)',
                               zip(range(-120, 380, 5), numbers))
        excess = subprocess.run(latest, capture_output=True)
        assert excess.returncode == 1 and not excess.stdout
        full = subprocess.run(outstanding, capture_output=True, check=True, text=True, timeout=10)
        assert full.stdout.splitlines() == numbers and not full.stderr
        connection.execute("INSERT INTO invoices (number, paid) VALUES ('INV-200', 0)")
        partial = subprocess.run(outstanding, capture_output=True, check=True, text=True, timeout=10)
        assert partial.stdout.splitlines() == [*numbers, 'INV-200'] and not partial.stderr

        # Match 26 unpaid invoices across two pages, even with two receipts on the first.
        connection.executemany('INSERT INTO receipts VALUES (?, ?, ?)',
                               [(f'REVIEW-{i}', i, 'import') for i in range(-120, 5, 5)] +
                               [('EXTRA', -120, 'import'), ('BANK', 5, 'bank'), ('OTHER', 10, 'cash')])
        review = [*outstanding, '--', 'import', 'bank']
        assert subprocess.check_output(review, text=True, timeout=10).splitlines() == numbers[:26]
        assert subprocess.check_output([*outstanding, '--', 'missing']) == (
            b'No outstanding invoices with matching receipts.\n')
        limit = [*review, *(['import'] * 252)]
        assert subprocess.check_output(limit, text=True, timeout=10).splitlines() == numbers[:26]
        excess = subprocess.run([*limit, 'cash'], capture_output=True)
        assert excess.returncode == 2 and not excess.stdout
        assert excess.stderr == b'Specify at most 254 receipt sources.\n'

        pages = ['./build/invoice-pages', live, '--']
        assert subprocess.check_output([*pages, 'due']) == b'No due dates.\n'
        connection.executemany('INSERT INTO invoices (id, number, paid, paid_at) VALUES (?, ?, 1, ?)', [
            (501, 'A', 0), (500, 'B', 0), (502, 'C', -1), (503, 'D', None), (504, 'E', None), (505, 'F', None)])
        subprocess.check_output([*payout, 'A', '{"gross":"0.35","fee":"0.31"}'])
        summary = (b'Gross: 10000000020.24, fees: 0.62, net: 10000000019.62, '
                   b'range: 0.35 to 9999999999.99\n')
        free = b'Fee 0.00: payouts: 1, gross: 9999999999.99, range: 9999999999.99 to 9999999999.99\n'
        charged = b'Fee 0.31: payouts: 2, gross: 20.25, range: 0.35 to 19.90\n'
        assert subprocess.check_output([*payouts, '20.250']) == summary + free + charged
        assert subprocess.check_output([*payouts, '20.26']) == summary + free
        assert subprocess.check_output([*payouts, '10000000000']) == summary + b'No matching fee groups.\n'
        for threshold in ('20.251', '92233720368547758.08'):
            invalid = subprocess.run([*payouts, threshold], capture_output=True)
            assert invalid.returncode == 1 and not invalid.stdout
            assert invalid.stderr == b'Minimum must fit signed 64-bit cents exactly.\n'

        paid_token = check_pages([*pages, 'paid'], [
            'INV-001: 2024-02-29T23:15:00.123456Z', 'A: 1970-01-01T00:00:00Z',
            'B: 1970-01-01T00:00:00Z', 'C: 1969-12-31T23:59:59.999999Z',
            'F: unknown', 'E: unknown', 'D: unknown', 'INV-002: unknown'])
        # Paid invoice 17 has a deadline too. Only outstanding invoices should appear.
        connection.executemany('INSERT INTO invoice_due_dates (id, invoice_id, due_on) VALUES (?, ?, ?)', [
            (1, 17, 0), (8, -120, 19782), (4, -115, 19782), (6, -110, 19782),
            (9, -105, 19781), (2, -100, 19783)])
        due_token = check_pages([*pages, 'due'], [
            'INV-196: 2024-02-28', 'INV-198: 2024-02-29', 'INV-197: 2024-02-29',
            'INV-199: 2024-02-29', 'INV-195: 2024-03-01'])
        for view, token in [('paid', due_token), ('due', paid_token), ('paid', ''), ('due', 'bad!')]:
            invalid = subprocess.run([*pages, view, 'after', token], capture_output=True, timeout=5)
            assert invalid.returncode == 2 and not invalid.stdout

        connection.execute("UPDATE invoices SET number = 'INV-999' WHERE id = 17")
        for request in (report, imported):
            missing = subprocess.run(request, capture_output=True)
            assert missing.returncode == 1 and not missing.stdout
            assert missing.stderr == b'Invoice not found.\n'

        pickup = ['./build/create-pickup', writer]
        summary = subprocess.check_output(pickup, text=True)
        duplicate = subprocess.run(pickup, capture_output=True)
        assert duplicate.returncode == 1 and not duplicate.stdout
        # The duplicate invoice must roll back the second billing address too.
        assert connection.execute("SELECT count(*) FROM addresses WHERE label = 'Counter'").fetchone() == (1,)
        [(delivery, invoice, billing)] = connection.execute('''
            SELECT d.id, i.id, a.id FROM deliveries d
            JOIN invoices i ON i.id = d.invoice_id JOIN addresses a ON a.id = d.billing_id
            WHERE i.number = 'INV-PICKUP' AND i.paid = 0 AND a.label = 'Counter' AND d.shipping_id IS NULL
              AND d.signature_required = 1 AND d.signature_received IS NULL
        ''').fetchall()
        assert summary == f'Pickup {delivery} for invoice {invoice}, billing address {billing}\n'
