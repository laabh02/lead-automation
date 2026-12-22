import json
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from leaddesk.common import RuleError
from leaddesk.store import Store
from leaddesk.discovery import Discovery


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'work')
        self.root = Path(self.tmp.name)
        self.store = Store(self.root / 'test.db')
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def response(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return {'status':200, 'headers':{}, 'body':json.dumps({'version':0.6,'elements':[],'osm3s':{}}).encode(), 'url':url}

    def service(self, fetch=None):
        return Discovery(self.store, self.root / 'discovery.secret', fetch=fetch or self.response)

    def test_nextgis_connection_tests_and_encrypts_key_without_exposing_it(self):
        service = self.service()
        service.connect('test-key-1234567890')
        self.assertEqual(self.calls[0][0], 'https://overpass.nextgis.com/test-key-1234567890/api/interpreter')
        self.assertEqual(self.store.settings()['discovery_provider'], 'nextgis')
        self.assertNotIn(b'test-key-1234567890', (self.root / 'discovery.secret').read_bytes())
        self.assertNotIn('test-key-1234567890', json.dumps(service.status()))
        self.assertTrue(service.status()['connected'])

    def test_full_provider_link_is_accepted_but_other_hosts_are_rejected(self):
        self.service().connect('https://overpass.nextgis.com/test-key-1234567890/api/interpreter')
        with self.assertRaises(RuleError): self.service().connect('https://attacker.com/test-key-1234567890/api/interpreter')

    def test_key_rejection_is_not_hidden_as_generic_network_failure(self):
        def reject(url, **kwargs):
            return {'status':401, 'headers':{}, 'body':b'no key', 'url':url}
        with self.assertRaisesRegex(RuleError, 'key'):
            self.service(reject).connect('test-key-1234567890')
        self.assertFalse((self.root / 'discovery.secret').exists())

    def test_rate_limit_honors_retry_after_without_reissuing(self):
        service = self.service()
        service.connect('test-key-1234567890')
        calls = []
        def limited(url, **kwargs):
            calls.append(url)
            return {'status':429,'headers':{'retry-after':'120'},'body':b'limited','url':url}
        service.fetch = limited
        with self.assertRaisesRegex(RuleError, '120'):
            service.request('[out:json];out;')
        with self.assertRaisesRegex(RuleError, 'wait'):
            service.request('[out:json];out;')
        self.assertEqual(len(calls), 1)

    def test_certificate_failure_is_not_bypassed(self):
        def broken(url, **kwargs): raise ssl.SSLCertVerificationError('certificate invalid')
        with self.assertRaisesRegex(RuleError, 'certificate'):
            self.service(broken).connect('test-key-1234567890')

    def test_connect_redirect_cannot_forward_key_to_another_domain(self):
        self.service().connect('test-key-1234567890')
        self.assertEqual(self.calls[0][1]['restrict_domain'], 'overpass.nextgis.com')

    def test_same_host_http_redirect_cannot_expose_key(self):
        from leaddesk.network import fetch_public
        destinations=[]
        def request(url,*args,**kwargs):
            destinations.append(url)
            if url.startswith('https:'):
                return {'status':302,'body':b'','headers':{'location':url.replace('https:','http:',1)},'url':url}
            return self.response(url)
        service=self.service(fetch_public)
        with patch('leaddesk.network._request',side_effect=request), patch('leaddesk.network.socket.getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',443))]):
            with self.assertRaises(RuleError):service.connect('test-key-1234567890')
        self.assertEqual(len(destinations),1)

    def test_fetch_layer_failure_replaces_stale_success_diagnostic(self):
        service=self.service()
        service.connect('test-key-1234567890')
        def broken(url,**kwargs):raise RuleError('This website address could not be resolved.')
        service.fetch=broken
        with self.assertRaises(RuleError):service.request('[out:json];out;')
        self.assertEqual(service.status()['health']['status'],'connection_error')

    def test_disconnect_does_not_change_gmail_sending_preferences(self):
        service = self.service()
        service.connect('test-key-1234567890')
        before = self.store.settings()['mode']
        service.disconnect()
        self.assertFalse((self.root / 'discovery.secret').exists())
        self.assertEqual(self.store.settings()['mode'], before)

    def test_html_landing_page_is_not_treated_as_map_data(self):
        def landing(url, **kwargs): return {'status':200,'headers':{},'body':b'<html>Sign in</html>','url':url}
        with self.assertRaisesRegex(RuleError, 'map data'):
            self.service(landing).connect('test-key-1234567890')


if __name__ == '__main__': unittest.main()
