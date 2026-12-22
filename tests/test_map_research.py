import unittest
from leaddesk.common import RuleError
from leaddesk.research import build_query, parse_osm, resolve_area, distance_metres, discover
from leaddesk.ranking import rank_lead


class MapResearchTests(unittest.TestCase):
    def listing(self, identifier, lat=51.5, lon=-.12, **tags):
        return {'type':'node','id':identifier,'lat':lat,'lon':lon,'tags':{'name':f'Business {identifier}',**tags}}

    def test_coordinates_and_radius_are_validated(self):
        area=resolve_area(latitude=12.34,longitude=56.78,radius_km=5)
        self.assertEqual((area['latitude'],area['longitude'],area['radius_km']),(12.34,56.78,5))
        for values in ({'latitude':91,'longitude':0},{'latitude':0,'longitude':float('nan')},{'latitude':0},{'city':'London','latitude':0,'longitude':0},{'latitude':0,'longitude':0,'radius_km':26}):
            with self.subTest(values=values),self.assertRaises(RuleError):resolve_area(**values)

    def test_city_shortcut_uses_same_geographic_query(self):
        self.assertEqual(resolve_area(city='London')['latitude'],51.5074)
        q=build_query(None,'Home services',latitude=12.34,longitude=56.78,radius_km=5)
        self.assertIn('around:5000,12.34,56.78',q)

    def test_distance_across_date_line_and_radius_boundary(self):
        self.assertLess(distance_metres(0,179.999,0,-179.999),230)
        data={'elements':[self.listing(1,0,0,craft='builder'),self.listing(2,.02,0,craft='builder')]}
        results=parse_osm(data,'','Home services',50,latitude=0,longitude=0,radius_km=1)
        self.assertEqual([x['source_key'] for x in results],['node:1'])

    def test_all_categories_has_every_supported_category(self):
        q=build_query('London','All categories')
        for tag in ('carpenter','hvac','financial_advisor','interior_design','guest_house','restaurant'):
            self.assertIn(tag,q)
        self.assertNotIn('out tags center 150',q)

    def test_no_website_social_profiles_and_branches_are_kept(self):
        data={'elements':[self.listing(1,craft='builder',email='hi@business.com'),self.listing(2,craft='builder',website='https://facebook.com/a'),self.listing(3,craft='builder',website='https://chain.com'),self.listing(4,craft='builder',website='https://chain.com')]}
        results=parse_osm(data,'London','All categories',50)
        self.assertEqual(len(results),4)
        by_id={x['source_key']:x for x in results}
        self.assertEqual(by_id['node:1']['website_status'],'no_website_listed')
        self.assertEqual(by_id['node:2']['website_status'],'social_only')
        self.assertEqual(by_id['node:2']['website'],'')
        self.assertEqual(by_id['node:3']['category'],'Home services')

    def test_ranking_happens_before_result_limit(self):
        data={'elements':[self.listing(1,website='https://ordinary.com'),self.listing(2,craft='builder',email='hello@builder.com',phone='+44 20 1234')]}
        results=parse_osm(data,'London','All categories',1)
        self.assertEqual(results[0]['source_key'],'node:2')

    def test_social_contact_tags_are_labelled(self):
        results=parse_osm({'elements':[self.listing(1,**{'contact:facebook':'https://facebook.com/business'})]},'','All categories')
        self.assertEqual(results[0]['website_status'],'social_only')
        self.assertEqual(results[0]['social_url'],'https://facebook.com/business')

    def test_score_breakdown_is_capped_and_chain_neutral(self):
        lead={'name':'Business','category':'Home services','email':'hello@business.com','phone':'123','source_key':'node:1','latitude':0,'longitude':0,'website_status':'website','website':'https://business.com','audit':{'status':'checked','issues':[{'code':x} for x in ['contact','viewport','title','https']]}}
        ranked=rank_lead(lead)
        self.assertEqual(ranked['score'],100)
        self.assertEqual(rank_lead({**lead,'brand':'Large chain'})['score'],100)
        unavailable=rank_lead({**lead,'audit':{'status':'unavailable','issues':[]}})
        self.assertEqual(unavailable['parts'][1]['value'],0)
        self.assertTrue(unavailable['provisional'])

    def test_no_listed_site_is_provisional_not_proven_absence(self):
        ranked=rank_lead({'name':'Studio','category':'Home services','website':'','website_status':'no_website_listed'})
        self.assertEqual(ranked['parts'][1]['value'],25)
        self.assertTrue(ranked['provisional'])

    def test_cache_isolates_coordinates_radius_and_category(self):
        class Memory:
            def __init__(self):self.values={}
            def cache_get(self,key):return self.values.get(key)
            def cache_put(self,key,value):self.values[key]=value
            def leads(self):return []
        class Provider:
            def __init__(self):self.calls=[]
            def request(self,query):self.calls.append(query);return {'elements':[]}
        store,provider=Memory(),Provider()
        def search(lat=12,radius=1,category='All categories'):
            return discover(None,category,50,store,provider,latitude=lat,longitude=34,radius_km=radius)
        self.assertFalse(search()[1]);self.assertTrue(search()[1])
        self.assertFalse(search(lat=13)[1]);self.assertFalse(search(radius=5)[1])
        self.assertFalse(search(category='Home services')[1])
        self.assertEqual(len(provider.calls),4)


if __name__=='__main__':unittest.main()
