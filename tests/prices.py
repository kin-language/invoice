import json
import subprocess
import time
from contextlib import closing
from http.client import HTTPConnection


endpoint = '127.0.0.1:18492'
base = ['./build/prices', '--allow-http-listen=' + endpoint]
read, write = [f'--allow-http-cache-{op}=prices@http://{endpoint}' for op in ('read', 'write')]
for grants in ([read], [write], [read, write.replace('prices@', 'wrong@')], [read.replace('http:', 'https:'), write]):
    denied = subprocess.run(base + grants, capture_output=True, timeout=3)
    assert denied.returncode == 2 and not denied.stdout


def request(path='/prices', probe='', method='GET', status=200):
    with closing(HTTPConnection(endpoint, timeout=3)) as client:
        client.request(method, path, headers={'X-Probe': probe})
        response = client.getresponse()
        body = response.read()
        assert response.status == status, (response.status, body)
        if status == 200:
            assert json.loads(body) == {'prices': [
                {'sku': 'PEN', 'unitCents': 245},
                {'sku': 'ERASER', 'unitCents': 245},
                {'sku': 'PAD', 'unitCents': 650},
                {'sku': 'BOOK', 'unitCents': 1299},
            ]}, body
        return response.getheader('X-Cache')


for run in range(2):
    with subprocess.Popen(base + [read, write]) as server:
        try:
            for attempt in range(100):
                try:
                    request('/unrelated', status=404)
                    break
                except ConnectionRefusedError:
                    assert server.poll() is None and attempt < 99
                    time.sleep(0.01)
            request(method='POST', status=405)
            assert request('/prices?coupon=DEMO', probe='alpha') == 'miss'
            assert request(probe='beta') == 'hit'
            if run == 0:
                # The intervening hit must not restart the two-second timer.
                time.sleep(1.2)
                assert request() == 'hit'
                time.sleep(1.1)
                assert request() == 'miss'
                assert request() == 'hit'
        finally:
            server.terminate()
            assert server.wait(timeout=5) == 0
