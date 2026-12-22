import http.client
import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from leaddesk.server import create_server
from leaddesk.mail import reply_matches


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / 'work')
        self.server = create_server(Path(self.tmp.name), port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.token = self.server.app.token

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server.app.jobs.pool.shutdown(wait=True)
        self.tmp.cleanup()

    def call(self, method, path, payload=None, token=True, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        h = {'Content-Type':'application/json'}
        if token: h['X-LeadDesk-Token'] = self.token
        h.update(headers or {})
        c.request(method, path, json.dumps(payload) if payload is not None else None, h)
        response = c.getresponse()
        status, raw = response.status, response.read()
        c.close()
        return status, raw

    def test_write_without_token_is_rejected(self):
        status, _ = self.call('POST', '/api/sample', {}, token=False)
        self.assertEqual(status, 403)

    def test_foreign_origin_and_host_are_rejected(self):
        status, _ = self.call('POST', '/api/sample', {}, headers={'Origin':'https://other.com'})
        self.assertEqual(status, 403)
        status, _ = self.call('GET', '/api/state', headers={'Host':'evil.com'})
        self.assertEqual(status, 403)

    def test_sample_draft_approval_and_simulation_workflow(self):
        self.assertEqual(self.call('POST','/api/sample',{})[0],200)
        _, raw = self.call('GET','/api/state')
        state = json.loads(raw)
        self.assertEqual(len(state['leads']),3)
        self.assertTrue(all(x['demo'] for x in state['leads']))
        lead = state['leads'][0]
        _, raw = self.call('POST','/api/draft',{'lead_id':lead['id']})
        draft = json.loads(raw)['draft']
        _, raw = self.call('POST','/api/approve',{'items':[{'id':draft['id'],'revision':draft['revision']}]})
        self.assertEqual(json.loads(raw)['approved'],1)
        snapshot = self.server.app.state()['drafts'][0]
        status, raw = self.call('POST','/api/send',{'items':[{'id':snapshot['id'],'revision':snapshot['revision'],'send_token':snapshot['send_token']}],'mode':'simulation'})
        self.assertEqual(status,400,raw)
        self.assertIn(b'retired',raw)
        self.assertEqual(self.server.app.store.get_draft(draft['id'])['status'],'approved')

    def test_stale_send_confirmation_rejected_after_reapproval(self):
        s = self.server.app.store
        lead = s.add_lead('Business','https://business.com',email='hello@business.com')
        draft = s.draft(lead['id'],'Hello','A website idea')
        s.approve(draft['id'],draft['revision'])
        old = self.server.app.state()['drafts'][0]
        s.set_settings({'mode':'live'})
        s.set_settings({'mode':'simulation'})
        current = s.get_draft(draft['id'])
        s.approve(current['id'],current['revision'])
        status, _ = self.call('POST','/api/send',{'items':[{'id':old['id'],'revision':old['revision'],'send_token':old['send_token']}],'mode':'simulation'})
        self.assertEqual(status,400)
        self.assertEqual(s.get_draft(draft['id'])['status'],'approved')

    def test_state_never_contains_saved_secret(self):
        _, raw = self.call('GET','/api/state')
        self.assertNotIn(b'app_password',raw)
        self.assertNotIn(b'approval_hash',raw)

    def test_discovery_requires_connection_before_queueing(self):
        status, raw = self.call('POST','/api/discover',{'city':'London','category':'Home services','limit':5})
        self.assertEqual(status,400)
        self.assertIn(b'NextGIS',raw)
        self.assertEqual(self.server.app.jobs.snapshot(),[])

    def test_coordinate_discovery_http_and_saved_membership(self):
        self.server.app.store.set_settings({'discovery_provider':'public'})
        candidate={'name':'No listed site','website':'','source_key':'node:123','latitude':12.34,'longitude':56.78,'category':'Home services','distance_m':0}
        with patch('leaddesk.server.discover',return_value=([candidate],False)):
            status,raw=self.call('POST','/api/discover',{'latitude':12.34,'longitude':56.78,'radius_km':5,'limit':50})
            self.assertEqual(status,200,raw)
            started=json.loads(raw)
            deadline=time.monotonic()+10
            while any(j['status'] in ('queued','running') for j in self.server.app.jobs.snapshot()) and time.monotonic()<deadline:time.sleep(.01)
        status,raw=self.call('GET','/api/search/'+started['search_id'])
        saved=json.loads(raw)
        self.assertEqual(status,200)
        self.assertEqual(saved['latitude'],12.34)
        self.assertEqual(saved['radius_km'],5)
        self.assertEqual(len(saved['lead_ids']),1)
        self.assertEqual(saved['checked_count'],0)

    def test_invalid_map_search_does_not_queue(self):
        for payload in ({'latitude':91,'longitude':0},{'latitude':0,'longitude':0,'radius_km':26},{'latitude':0,'longitude':0,'limit':51}):
            status,_=self.call('POST','/api/discover',payload)
            self.assertEqual(status,400)
        self.assertEqual(self.server.app.jobs.snapshot(),[])

    def test_connected_discovery_imports_results_without_returning_key(self):
        def response(url, **kwargs):
            payload={'version':0.6,'elements':[{'type':'node','id':42,'lat':51.5074,'lon':-0.1278,'tags':{'craft':'builder','name':'Fixture Builder','website':'https://fixture-builder.com','email':'hello@fixture-builder.com'}}]}
            return {'status':200,'headers':{},'url':url,'body':json.dumps(payload).encode()}
        self.server.app.discovery.fetch=response
        status, raw=self.call('POST','/api/discovery-connect',{'connection':'test-key-1234567890'})
        self.assertEqual(status,200,raw)
        self.assertNotIn(b'test-key-1234567890',raw)
        with patch('leaddesk.server.audit_site',return_value={'status':'checked','score':40,'issues':[],'contacts':[]}):
            status,raw=self.call('POST','/api/discover',{'city':'London','category':'Home services','limit':5})
            self.assertEqual(status,200,raw)
            deadline=time.monotonic()+3
            while any(j['status'] in ('queued','running') for j in self.server.app.jobs.snapshot()) and time.monotonic()<deadline:
                time.sleep(.01)
        leads=self.server.app.store.leads()
        self.assertEqual(len(leads),1)
        self.assertEqual(leads[0]['name'],'Fixture Builder')
        _,raw=self.call('GET','/api/state')
        self.assertNotIn(b'test-key-1234567890',raw)
        self.assertTrue(json.loads(raw)['discovery']['connected'])

    def test_csv_export_neutralizes_spreadsheet_formulas(self):
        self.server.app.store.add_lead('=1+1','https://business.com')
        _, raw = self.call('GET','/api/export')
        self.assertIn(b"'=1+1",raw)

    def test_reply_matching_requires_sender_and_thread(self):
        sent = {'recipient':'hello@business.com','message_id':'<unique@mail>','sent_at':'2026-01-01T00:00:00+00:00'}
        self.assertTrue(reply_matches(sent,'hello@business.com','<unique@mail>','2026-01-02T00:00:00+00:00'))
        self.assertFalse(reply_matches(sent,'other@business.com','<unique@mail>','2026-01-02T00:00:00+00:00'))
        self.assertFalse(reply_matches(sent,'hello@business.com','<unrelated@mail>','2026-01-02T00:00:00+00:00'))


if __name__ == '__main__': unittest.main()
