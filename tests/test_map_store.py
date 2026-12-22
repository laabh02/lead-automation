import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from leaddesk.store import Store


class MapStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'work')
        self.path=Path(self.temp.name)/'test.db'
    def tearDown(self):self.temp.cleanup()

    def test_no_site_and_separate_branches_survive_rediscovery(self):
        s=Store(self.path)
        first=s.add_lead('No listed site','',source_key='node:1',latitude=1,longitude=1)
        a=s.add_lead('Branch A','https://chain.com',source_key='node:2',latitude=1,longitude=1)
        b=s.add_lead('Branch B','https://chain.com',source_key='node:3',latitude=2,longitude=2)
        self.assertNotEqual(a['id'],b['id'])
        self.assertEqual(s.add_lead('Repeated','',source_key='node:1')['id'],first['id'])
        self.assertEqual(len(s.leads()),3)

    def test_migration_preserves_draft_approvals_and_suppression(self):
        # Hand-built legacy schema reproduces the shipped database, not the new constructor.
        c=sqlite3.connect(self.path)
        c.executescript("""CREATE TABLE leads(id INTEGER PRIMARY KEY,name TEXT NOT NULL,website TEXT NOT NULL,domain TEXT UNIQUE NOT NULL,email TEXT DEFAULT '',category TEXT DEFAULT '',city TEXT DEFAULT '',source_url TEXT DEFAULT '',contact_source TEXT DEFAULT '',demo INTEGER DEFAULT 0,blocked INTEGER DEFAULT 0,replied INTEGER DEFAULT 0,audit_json TEXT DEFAULT '{}',score INTEGER DEFAULT 0,created TEXT,updated TEXT);
        INSERT INTO leads(id,name,website,domain,email,source_url) VALUES(7,'Original','https://original.com','original.com','hi@original.com','https://www.openstreetmap.org/node/77');
        CREATE TABLE drafts(id INTEGER PRIMARY KEY,lead_id INTEGER NOT NULL REFERENCES leads(id),recipient TEXT,subject TEXT,body TEXT,revision INTEGER DEFAULT 1,status TEXT DEFAULT 'draft',approval_hash TEXT DEFAULT '',mode TEXT DEFAULT '',sender TEXT DEFAULT '',parent_id INTEGER REFERENCES drafts(id),created TEXT,sent_at TEXT DEFAULT '',message_id TEXT DEFAULT '',error TEXT DEFAULT '');
        INSERT INTO drafts(id,lead_id,recipient,subject,body,status,approval_hash) VALUES(9,7,'hi@original.com','Hello','Saved body','approved','unchanged-hash');
        CREATE TABLE suppressed(email TEXT PRIMARY KEY,reason TEXT,created TEXT);
        INSERT INTO suppressed VALUES('blocked@business.com','Stopped','2026-01-01');""")
        c.commit();c.close()
        s=Store(self.path)
        self.assertEqual(s.lead(7)['source_key'],'node:77')
        self.assertEqual(s.get_draft(9)['approval_hash'],'unchanged-hash')
        self.assertEqual(s.get_draft(9)['status'],'approved')
        with s.db() as c:
            self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])
            self.assertEqual(c.execute('SELECT count(*) FROM suppressed').fetchone()[0],1)
        s.add_lead('Another location','https://original.com',source_key='node:78')
        self.assertEqual(len(s.leads()),2)

    def test_rediscovery_refreshes_listing_and_cancels_changed_evidence_approval(self):
        s=Store(self.path)
        lead=s.add_lead('Business','',source_key='node:1',email='old@business.com',contact_source='https://www.openstreetmap.org/node/1')
        draft=s.draft(lead['id'],'A website idea','Review this idea.')
        approved=s.approve(draft['id'],draft['revision'])
        updated=s.add_lead('Business','https://business.com',source_key='node:1',email='new@business.com',contact_source='https://www.openstreetmap.org/node/1')
        self.assertEqual(updated['id'],lead['id'])
        self.assertEqual(updated['website'],'https://business.com/')
        self.assertEqual(updated['website_status'],'website')
        self.assertEqual(updated['email'],'new@business.com')
        self.assertEqual(updated['audit'].get('status'),'unchecked')
        saved=s.get_draft(approved['id'])
        self.assertEqual(saved['body'],approved['body'])
        self.assertEqual(saved['status'],'draft')
        self.assertEqual(saved['approval_hash'],'')
        s.set_contact(lead['id'],'manual@business.com')
        self.assertEqual(s.add_lead('Business','https://business.com',source_key='node:1',email='listed@business.com')['email'],'manual@business.com')

    def test_search_membership_distance_and_restore(self):
        s=Store(self.path)
        search=s.create_search({'latitude':0,'longitude':0,'radius_km':10,'category':'All categories','limit':50})
        lead=s.add_lead('Business','',source_key='node:1',latitude=0,longitude=.01)
        s.attach_search_lead(search['id'],lead['id'],1112)
        s.update_search(search['id'],status='done',message='Saved')
        restored=Store(self.path).latest_search()
        self.assertEqual(restored['lead_ids'],[lead['id']])
        self.assertEqual(restored['status'],'done')
        self.assertEqual(s.leads()[0]['distance_m'],1112)


if __name__=='__main__':unittest.main()
