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
check({'items': [{'name': 'Pen', 'unitCents': '245'}, {'quantity': -1}], 'shipping': {}}, error=(
    'Wrong type at /items/0/unitCents\n'
    'Json::Range at /items/1/quantity\n'
    'Missing field at /items/1/name\n'
    'Missing field at /items/1/unitCents\n'
    'Missing field at /shipping/name\n'
    'Missing field at /shipping/unitCents'
))
check({'items': [{}], 'extra': True}, error='Unknown field at /extra')
check({'items': [dict(line, quantity=-1), dict(line, unitCents=False), dict(line, discountCents=-1)]}, error=(
    'Json::Range at /items/0/quantity\n'
    'Wrong type at /items/1/unitCents\n'
    'Json::Range at /items/2/discountCents'
))
check({'items': [False] * 16}, error='\n'.join(f'Wrong type at /items/{i}' for i in range(16)))
check({'items': [False] * 17}, error='Invoice JSON exceeds validation limits.')


def check_labels(items, error=''):
    result = subprocess.run(
        ['./build/check-labels', '--allow-stdin'],
        input=json.dumps({'items': items}), text=True, capture_output=True,
    )
    assert (result.returncode, result.stdout, result.stderr) == (1 if error else 0, '', error), result


# Only printable labels require nonblank names.
check({'items': [{'name': '', 'unitCents': 245}]}, 245)
check_labels([{'name': '', 'unitCents': False, 'details': ['Blue', ' \t']}], error=(
    'Json::NotBlankAscii at /items/0/name\n'
    'Wrong type at /items/0/unitCents\n'
    'Json::NotBlankAscii at /items/0/details/1\n'
))
check_labels([{'name': ' Pen ', 'unitCents': 245}, {'name': 'Book', 'unitCents': 0, 'details': ['\u00a0']}])

limit = '🖊' * 255
padded = '\t ' + limit + ' \n'
check_labels([{'name': padded, 'unitCents': 245, 'details': ['Blue', padded]}])
check_labels([{'name': ' ' + limit + 'X ', 'unitCents': False, 'details': ['Blue', limit + '\u00a0']}], error=(
    'Json::MaxCodePoints at /items/0/name\n'
    'Wrong type at /items/0/unitCents\n'
    'Json::MaxCodePoints at /items/0/details/1\n'
))
check({'items': [{'name': padded, 'unitCents': 245}]}, error='Json::MaxCodePoints at /items/0/name')
