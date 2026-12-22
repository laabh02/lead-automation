import base64
import http.client
import json
import secrets
import tempfile
import threading
import unittest
from pathlib import Path

from leaddesk.server import create_server


class HostedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.host = 'test-app.onrender.com'
        self.password = secrets.token_urlsafe(32)
        self.authorization = 'Basic ' + base64.b64encode(
            ('leaddesk:' + self.password).encode()).decode()
        self.server = create_server(Path(self.tmp.name), 0, public_hostname=self.host,
                                    password=self.password)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.app.jobs.pool.shutdown(wait=True)
        self.tmp.cleanup()

    def call(self, method, path, data=None, *, auth=True, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        request_headers = {'Host': self.host, 'Content-Type': 'application/json',
                           'X-LeadDesk-Token': self.server.app.token}
        if auth:
            request_headers['Authorization'] = self.authorization
        request_headers.update(headers or {})
        try:
            conn.request(method, path, json.dumps(data) if data is not None else None,
                         request_headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    def test_health_is_public_but_app_and_api_require_password(self):
        self.assertEqual(self.call('GET', '/healthz', auth=False)[0], 200)
        self.assertEqual(self.call('GET', '/', auth=False)[0], 401)
        self.assertEqual(self.call('GET', '/api/opportunity-state', auth=False)[0], 401)
        self.assertEqual(self.call('GET', '/', headers={'Authorization': 'Basic invalid'})[0], 401)
        self.assertEqual(self.call('GET', '/', headers={'Host': 'other.example'})[0], 403)
        self.assertEqual(self.call('GET', '/')[0], 200)

    def test_opportunity_workflow_and_origin_protection(self):
        state = json.loads(self.call('GET', '/api/opportunity-state')[1])
        self.assertNotIn(self.password, json.dumps(state))
        data = {'title': 'Website redesign', 'url': 'https://example.com/project'}
        self.assertEqual(self.call('POST', '/api/opportunity-add', data,
                                   headers={'Origin': 'https://foreign.example'})[0], 403)
        self.assertEqual(self.call('POST', '/api/opportunity-add', data,
                                   headers={'X-LeadDesk-Token': ''})[0], 403)
        self.assertEqual(self.call('POST', '/api/opportunity-add', data,
                                   headers={'Origin': 'https://' + self.host})[0], 200)
        self.assertEqual(len(json.loads(self.call('GET', '/api/opportunity-state')[1])['items']), 1)

    def test_legacy_endpoints_blocked_and_missing_password_fails_closed(self):
        self.assertEqual(self.call('GET', '/api/state')[0], 404)
        self.assertEqual(self.call('GET', '/api/export')[0], 404)
        self.assertEqual(self.call('POST', '/api/add', {})[0], 404)
        with self.assertRaises(ValueError):
            create_server(self.tmp.name, 0, public_hostname=self.host)
