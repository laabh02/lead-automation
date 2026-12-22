import unittest
from datetime import datetime, timezone
from leaddesk.opportunity_rank import rank_opportunity, validate_assessment
from leaddesk.common import RuleError

class RankingTests(unittest.TestCase):
    def item(self,**extra):
        return {'title':'Website build','budget':'INR 20000','description':'A detailed website specification. '*20+'Deliver contact form and tests, with acceptance criteria.',
                'skills':'HTML','published':'2026-10-31T00:00:00Z','assessment':{'budget_amount':20000,'currency':'INR','budget_unit':'project','fee_percent':0,'effort_min':20,'effort_max':40,'deadline':'2026-11-15'},**extra}
    def rank(self,item,preferences=None):return rank_opportunity(item,'Websites & web apps',preferences,at=datetime(2026,10,31,tzinfo=timezone.utc))
    def test_weights_and_cautious_hourly_value(self):
        rank=self.rank(self.item())
        self.assertEqual([p['max'] for p in rank['parts']],[30,25,20,15,10])
        self.assertEqual(rank['net_hourly_inr'],500)
        self.assertEqual(rank['parts'][0]['value'],30)
        self.assertEqual(rank['score'],100)
    def test_platform_fees_reduce_payment_score(self):
        item=self.item();item['assessment']['fee_percent']=20
        self.assertEqual(self.rank(item)['net_hourly_inr'],400)
        self.assertEqual(self.rank(item)['parts'][0]['value'],24)
    def test_unknown_budget_fees_and_conversion_are_provisional(self):
        for field in ('budget_amount','fee_percent'):
            item=self.item();item['assessment'].pop(field)
            rank=self.rank(item)
            self.assertTrue(rank['provisional']);self.assertIsNone(rank['net_hourly_inr'])
        item=self.item();item['assessment']['currency']='USD'
        self.assertIsNone(self.rank(item)['net_hourly_inr'])
        item['assessment']['inr_rate']=80
        self.assertEqual(self.rank(item)['net_hourly_inr'],40000)
    def test_schedule_uses_twenty_hours_and_one_main_project(self):
        rank=self.rank(self.item(),{'active_projects':1})
        self.assertEqual(rank['parts'][3]['value'],0)
        item=self.item();item['assessment']['deadline']='2026-11-01'
        self.assertEqual(self.rank(item)['parts'][3]['value'],0)
    def test_no_budget_and_new_client_remain_eligible(self):
        rank=self.rank(self.item(budget='Unknown',assessment={}))
        self.assertTrue(rank['provisional']);self.assertIn('Budget needs confirmation',rank['uncertainties'])
        self.assertIn('Unverified client',rank['client_flags'])
        self.assertEqual(rank['parts'][1]['value'],25)
    def test_invalid_effort_fees_and_nonfinite_values(self):
        for values in ({'effort_min':20,'effort_max':5},{'fee_percent':101},{'budget_amount':float('nan')},{'inr_rate':-1}):
            with self.subTest(values=values),self.assertRaises(RuleError):validate_assessment(values)

    def test_one_effort_bound_respects_entered_minimum(self):
        item=self.item();item['assessment'].pop('effort_max');item['assessment']['effort_min']=100
        rank=self.rank(item)
        self.assertGreaterEqual(rank['effort_max'],100)
        self.assertLessEqual(rank['net_hourly_inr'],200)

    def test_stored_freelancer_budget_remains_usable(self):
        rank=self.rank(self.item(source='Freelancer',budget='500 – 1000 USD project budget',assessment={}))
        self.assertEqual(rank['inputs']['budget_amount'],500)
        self.assertEqual(rank['inputs']['currency'],'USD')
        self.assertIsNone(rank['net_hourly_inr'])

if __name__=='__main__':unittest.main()
