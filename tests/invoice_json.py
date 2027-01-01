import json
import subprocess


def check(invoice, cents=None, error=None):
    result = subprocess.run(
        ['./build/import', '--allow-stdin', '--', '--format=cents'],
        input=json.dumps(invoice), text=True, capture_output=True,
    )
    expected = (1, '', error + '\n') if error else (0, f'{cents}\n', '')
    assert (result.returncode, result.stdout, result.stderr) == expected, result


line = {'name': 'Pen', 'unitCents': 999999999, 'quantity': 1000000}
check({'items': [line] * 4096, 'shipping': line}, 4096999995903000000)
check({'items': [line] * 4097}, error='Json::Count at /items')
check({'shipping': dict(line, name='🖊' * 255, quantity=0)}, 0)
check({'shipping': dict(line, name='🖊' * 256)}, error='Json::MaxCodePoints at /shipping/name')
for field, value in [('unitCents', 1000000000), ('quantity', 1000001), ('discountCents', -1)]:
    check({'items': [line, {**line, field: value}]}, error=f'Json::Range at /items/1/{field}')
check({'discountCents': -1}, error='Json::Range at /discountCents')
