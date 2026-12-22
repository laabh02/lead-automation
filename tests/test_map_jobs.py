import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from leaddesk.common import RuleError
from leaddesk.server import Application


class MapJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'work')
        self.app=Application(Path(self.tmp.name))
        self.app.store.set_settings({'discovery_provider':'public'})
    def tearDown(self):
        self.app.jobs.pool.shutdown(wait=True)
        self.tmp.cleanup()
    def wait(self):
        deadline=time.monotonic()+30
        while any(j['status'] in ('queued','running') for j in self.app.jobs.snapshot()) and time.monotonic()<deadline:time.sleep(.01)
        self.assertFalse(any(j['status'] in ('queued','running') for j in self.app.jobs.snapshot()),'Background jobs must finish before assertions')
    def candidate(self,n,lat=0,website=True):
        return {'name':str(n),'website':f'https://business{n}.com' if website else '', 'source_key':f'node:{n}',
                'latitude':lat,'longitude':0,'category':'Home services','distance_m':n,'website_status':'website' if website else 'no_website_listed'}

    def test_fifty_saved_and_only_twenty_websites_checked(self):
        checked=[]
        def audit(url,*args):checked.append(url);return {'status':'checked','issues':[],'contacts':[]}
        candidates=[self.candidate(n,website=n>10) for n in range(1,51)]
        with patch('leaddesk.server.discover',return_value=(candidates,False)),patch('leaddesk.server.audit_site',side_effect=audit):
            response=self.app.action('discover',{'latitude':0,'longitude':0,'category':'All categories','limit':50})
            self.wait()
            self.assertEqual(len(self.app.store.search(response['search_id'])['lead_ids']),50)
            self.assertEqual(len(checked),20)
            self.app.action('search-next',{'search_id':response['search_id']})
            self.wait()
            self.assertEqual(len(checked),40)

    def test_newest_selection_skips_queued_older_location(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def discovery(city,category,limit,store,connection=None,**kwargs):
            lat=kwargs['latitude'];calls.append(lat)
            if lat==1:entered.set();release.wait(3)
            return [self.candidate(int(lat),lat,False)],False
        with patch('leaddesk.server.discover',side_effect=discovery):
            first=self.app.action('discover',{'latitude':1,'longitude':0,'category':'All categories'})
            self.assertTrue(entered.wait(1))
            self.app.action('discover',{'latitude':2,'longitude':0,'category':'All categories'})
            newest=self.app.action('discover',{'latitude':3,'longitude':0,'category':'All categories'})
            release.set();self.wait()
        self.assertEqual(calls,[1,3])
        self.assertEqual(self.app.store.latest_search()['id'],newest['search_id'])
        self.assertEqual(self.app.store.search(first['search_id'])['status'],'superseded')

    def test_concurrent_next_batch_is_reserved_once(self):
        search=self.app.store.create_search({'latitude':0,'longitude':0,'radius_km':1,'category':'All categories','limit':50})
        self.app.store.update_search(search['id'],status='done')
        start=threading.Barrier(2)
        def eligible(identifier):time.sleep(.15);return [1]
        def request():
            start.wait()
            try:return self.app.action('search-next',{'search_id':search['id']})
            except RuleError:return None
        with patch.object(self.app,'unchecked_websites',side_effect=eligible),patch.object(self.app.jobs,'submit',return_value='fixture-job') as submit:
            with ThreadPoolExecutor(max_workers=2) as workers:results=list(workers.map(lambda _:request(),range(2)))
            self.assertEqual(sum(x is not None for x in results),1)
            self.assertEqual(submit.call_count,1)

    def test_new_area_stops_older_audits_between_businesses(self):
        entered=threading.Event();release=threading.Event();checked=[]
        def discovery(city,category,limit,store,connection=None,**kwargs):
            return ([self.candidate(n) for n in range(1,4)] if kwargs['latitude']==1 else [self.candidate(99,website=False)]),False
        def audit(url,*args):
            checked.append(url);entered.set();release.wait(5)
            return {'status':'unavailable','issues':[],'contacts':[]}
        with patch('leaddesk.server.discover',side_effect=discovery),patch('leaddesk.server.audit_site',side_effect=audit):
            old=self.app.action('discover',{'latitude':1,'longitude':0})
            self.assertTrue(entered.wait(5))
            self.app.action('discover',{'latitude':2,'longitude':0})
            release.set();self.wait()
        self.assertEqual(len(checked),1)
        self.assertEqual(len(self.app.store.search(old['search_id'])['lead_ids']),3)
        self.assertEqual(self.app.store.latest_search()['status'],'done')

    def test_website_changed_during_audit_discards_obsolete_evidence(self):
        entered=threading.Event();release=threading.Event()
        lead=self.app.store.add_lead('Business','https://oldsite.com',source_key='node:1')
        def audit(url,*args):
            entered.set();release.wait(5)
            return {'status':'checked','issues':[{'code':'contact','source':url}],'contacts':[]}
        with patch('leaddesk.server.audit_site',side_effect=audit):
            self.app.action('audit',{'ids':[lead['id']]})
            self.assertTrue(entered.wait(5))
            self.app.store.add_lead('Business','https://newsite.com',source_key='node:1')
            release.set();self.wait()
        saved=self.app.store.lead(lead['id'])
        self.assertEqual(saved['website'],'https://newsite.com/')
        self.assertEqual(saved['audit'].get('status'),'unchecked')
        self.assertTrue(saved['provisional'])


if __name__=='__main__':unittest.main()
