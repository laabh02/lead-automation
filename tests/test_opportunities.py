import tempfile
import unittest
from pathlib import Path
from leaddesk.store import Store
from leaddesk.opportunities import Opportunities, normalize, score, parse_feed
from leaddesk.common import RuleError

class OpportunityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'work')
        self.board=Opportunities(Store(Path(self.tmp.name)/'test.db'))
    def tearDown(self):self.tmp.cleanup()
    def item(self,**extra):return normalize({'title':'Build a website','url':'https://example.org/project/1','description':'A landing page with contact form','source':'Manual',**extra})
    def test_dedup_preserves_notes_proposal_and_status(self):
        a=self.board.save(self.item())
        self.board.edit(a['id'],{'status':'shortlisted','notes':'Ask scope','proposal':'Edited proposal'})
        b=self.board.save(self.item(title='Updated website project'))
        self.assertEqual(a['id'],b['id']);self.assertEqual(b['notes'],'Ask scope');self.assertEqual(b['proposal'],'Edited proposal')
    def test_rejects_unsafe_link(self):
        for url in ('javascript:alert(1)','http://localhost/test','https://127.0.0.1/test'):
            with self.assertRaises(RuleError):self.item(url=url)
    def test_unknowns_and_score_breakdown(self):
        item=self.item();rank=score(item)
        self.assertEqual(sum(x['value'] for x in rank['parts']),rank['score'])
        self.assertEqual(item['budget'],'Unknown');self.assertIn('Effort', ' '.join(rank['questions']))
    def test_source_failure_keeps_saved_results(self):
        self.board.save(self.item())
        self.board.fetch=lambda *a,**k: (_ for _ in ()).throw(TimeoutError())
        result=self.board.refresh()
        self.assertEqual(len(self.board.items()),1);self.assertTrue(all(x['status']=='error' for x in result))
    def test_invalid_workflow(self):
        item=self.board.save(self.item())
        with self.assertRaises(RuleError):self.board.edit(item['id'],{'status':'sent'})

    def test_remotive_only_contract_and_freelance_with_attribution(self):
        job={'id':1,'title':'React developer','url':'https://remotive.com/remote-jobs/1','job_type':'contract','salary':'','description':'<p>Build web apps</p>'}
        results=parse_feed('Remotive',{'jobs':[job,{**job,'job_type':'full_time'},{**job,'url':'https://evil.com'}]})
        self.assertEqual(len(results),1);self.assertEqual(results[0]['source'],'Remotive')
        self.assertEqual(results[0]['description'],'Build web apps')

    def test_unrelated_developer_roles_are_not_web_projects(self):
        job={'title':'Embedded Firmware Developer','url':'https://remotive.com/remote-jobs/firmware','job_type':'contract','tags':['C++','Embedded']}
        self.assertEqual(parse_feed('Remotive',{'jobs':[job]}),[])

    def test_freelancer_budget_and_skills_preserved(self):
        job={'title':'Android app','seo_url':'android/test-app','type':'hourly','budget':{'minimum':10,'maximum':20},'currency':{'code':'USD'},'jobs':[{'name':'Android'}]}
        results=parse_feed('Freelancer apps',{'result':{'projects':[job]}})
        self.assertEqual(len(results),1);self.assertIn('/ hour',results[0]['budget']);self.assertEqual(results[0]['skills'],'Android')

    def test_cached_refresh_does_not_request_sources_again(self):
        calls=[]
        def fetch(url,**kwargs):
            import json
            calls.append(url)
            return {'status':200,'body':json.dumps({'jobs':[]} if 'remotive' in url else {'result':{'projects':[]}}).encode()}
        self.board.fetch=fetch
        self.board.refresh();self.board.refresh()
        self.assertEqual(len(calls),3)

    def test_ranking_preferences_and_estimates_survive_refresh_and_reopen(self):
        item=self.board.save(self.item())
        assessment={'budget_amount':20000,'currency':'INR','budget_unit':'project','fee_percent':10,'effort_min':10,'effort_max':20}
        self.board.edit(item['id'],{'status':'shortlisted','notes':'Keep','proposal':'Keep draft','assessment':assessment})
        self.board.preferences({'target_hourly':900,'weekly_hours':10,'active_projects':1})
        self.board.save(self.item(title='Updated website'))
        reopened=Opportunities(self.board.store).items()[0]
        self.assertEqual(reopened['assessment']['effort_max'],20)
        self.assertEqual(reopened['ranking']['net_hourly_inr'],900)
        self.assertEqual(reopened['ranking']['target_hourly'],900)
        self.assertEqual(reopened['ranking']['parts'][3]['value'],0)
        self.assertEqual(reopened['proposal'],'Keep draft')

    def test_notes_only_edit_does_not_override_updated_source_budget(self):
        source={'budget_amount':20000,'currency':'INR','budget_unit':'hour'}
        item=self.board.save(self.item(source_assessment=source))
        self.board.edit(item['id'],{'status':'shortlisted','notes':'Only notes','assessment':{}})
        updated=self.board.save(self.item(source_assessment={**source,'budget_amount':1000}))
        self.assertEqual(updated['assessment'],{})
        self.assertEqual(updated['ranking']['inputs']['budget_amount'],1000)
        self.assertEqual(updated['ranking']['inputs']['budget_unit'],'hour')

if __name__=='__main__':unittest.main()
