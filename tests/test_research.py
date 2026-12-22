import unittest
import json
import re
from urllib.parse import parse_qs
from unittest.mock import patch
from leaddesk.common import RuleError
from leaddesk.network import public_target, fetch_public
from leaddesk.research import inspect_html, parse_osm, audit_site, build_query, discover
from leaddesk.outreach import compose


class ResearchTests(unittest.TestCase):
    def test_business_query_has_enough_memory_for_provider_observed_requirement(self):
        from leaddesk.discovery import Discovery
        def provider(url, **kwargs):
            query=parse_qs(kwargs['data'].decode())['data'][0]
            allowance=int(re.search(r'\[maxsize:(\d+)\]',query).group(1))
            if allowance < 32 * 1024 * 1024:
                payload={'elements':[],'remark':'runtime error: Query ran out of memory. It would need at least 32 MB of RAM to continue.'}
            else:
                payload={'elements':[{'type':'node','id':42,'lat':51.5074,'lon':-0.1278,'tags':{'name':'Builder','website':'https://builder.com','craft':'builder'}}]}
            return {'status':200,'body':json.dumps(payload).encode(),'headers':{},'url':url}
        leads,_=discover('London','Home services',connection=Discovery(fetch=provider))
        self.assertEqual(leads[0]['name'],'Builder')
    def test_discovery_outage_offers_independent_manual_workflow(self):
        with patch('leaddesk.research.fetch_public', side_effect=TimeoutError()):
            with self.assertRaisesRegex(RuleError, 'Add a website / Import CSV'):
                discover('London','Home services')
    def test_query_string_survives_request_validation(self):
        with patch('leaddesk.network.socket.getaddrinfo', return_value=[(2,1,6,'',('8.8.8.8',443))]):
            parsed, _ = public_target('https://business.com/contact?location=london')
        self.assertEqual(parsed.query, 'location=london')
    def test_redirect_into_disallowed_path_is_not_downloaded(self):
        downloaded = []
        def request(url, *args, **kwargs):
            downloaded.append(url)
            if url.endswith('/robots.txt'):
                return {'status':200, 'body':b'User-agent: *\nDisallow: /private', 'headers':{}, 'url':url}
            if url.endswith('/'):
                return {'status':302, 'body':b'', 'headers':{'location':'/private'}, 'url':url}
            self.fail('Disallowed redirect destination was downloaded')
        with patch('leaddesk.network._request', side_effect=request), patch('leaddesk.network.socket.getaddrinfo', return_value=[(2,1,6,'',('8.8.8.8',443))]):
            result = audit_site('https://business.com/')
        self.assertEqual(result['status'], 'skipped')
        self.assertNotIn('https://business.com/private', downloaded)
    def test_local_and_private_networks_are_rejected(self):
        for url in ['http://127.0.0.1/', 'http://10.1.1.1/', 'http://[::1]/', 'file:///etc/passwd', 'https://user:pass@site.com/', 'http://169.254.169.254/']:
            with self.subTest(url=url), self.assertRaises(RuleError):
                public_target(url)

    def test_hostname_resolving_to_private_ip_is_rejected(self):
        with patch('leaddesk.network.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('192.168.0.5', 443))]):
            with self.assertRaises(RuleError): public_target('https://public-looking.com')

    def test_private_redirect_is_revalidated(self):
        with patch('leaddesk.network._request', return_value={'status':302, 'headers':{'location':'http://127.0.0.1/secret'},'body':b'', 'url':'https://good.com/'}), patch('leaddesk.network.socket.getaddrinfo', return_value=[(2,1,6,'',('8.8.8.8',443))]):
            with self.assertRaises(RuleError): fetch_public('https://good.com')

    def test_observations_do_not_invent_defects_on_complete_html(self):
        html = '<html><head><title>Studio</title><meta name="viewport" content="width=device-width"></head><body><h1>Studio services</h1><a href="/contact">Contact</a><a href="mailto:hello@studio.com">Email</a></body></html>'
        result = inspect_html(html, 'https://studio.com/')
        self.assertEqual(result['issues'], [])
        self.assertEqual(result['emails'], ['hello@studio.com'])
        self.assertEqual(result['contact_links'], ['https://studio.com/contact'])

    def test_script_text_cannot_be_used_as_a_published_email(self):
        result = inspect_html('<title>Studio</title><script>const email="fake@wrong.com"</script><p>Call us to discuss our professional building services, renovations and extensions. We work with local homeowners on carefully planned projects from design through completion.</p>', 'https://studio.com/')
        self.assertEqual(result['emails'], [])
        self.assertIn('viewport', [x['code'] for x in result['issues']])

    def test_dynamic_shell_is_uncertain_instead_of_a_high_opportunity(self):
        html = '<html><head><title>App</title></head><body><div id="root"></div><script src="app.js"></script></body></html>'
        def fetch(url, **kwargs):
            if url.endswith('/robots.txt'): return {'status':404,'body':b'','url':url,'headers':{}}
            return {'status':200,'body':html.encode(),'url':url,'headers':{'content-type':'text/html'}}
        result = audit_site('https://studio.com/', fetch=fetch)
        self.assertEqual(result['status'], 'limited')
        self.assertEqual(result['issues'], [])

    def test_robots_disallow_stops_page_download(self):
        def fetch(url, **kwargs):
            if url.endswith('/robots.txt'): return {'status':200,'body':b'User-agent: *\nDisallow: /','url':url,'headers':{}}
            self.fail('A disallowed page was fetched')
        result = audit_site('https://studio.com/', fetch=fetch)
        self.assertEqual(result['status'], 'skipped')

    def test_osm_import_includes_attribution_and_published_email(self):
        data = {'elements':[{'type':'node','id':42,'tags':{'name':'Builder Co','website':'https://builder.com','contact:email':'hello@builder.com'}}, {'type':'node','id':43,'tags':{'name':'No website'}}]}
        leads = parse_osm(data, 'London', 'Home services', 10)
        self.assertEqual(len(leads), 2)
        published=next(x for x in leads if x['source_key']=='node:42')
        self.assertEqual(published['source_url'], 'https://www.openstreetmap.org/node/42')
        self.assertEqual(published['email'], 'hello@builder.com')

    def test_query_inputs_are_allowlisted(self):
        with self.assertRaises(RuleError): build_query('London; out;', 'Home services')
        with self.assertRaises(RuleError): build_query('London', 'anything]')

    def test_outreach_uses_evidence_without_claiming_lost_revenue(self):
        subject, body = compose({'name':'Builder Co', 'website':'https://builder.com', 'audit':{'issues':[{'code':'viewport','title':'No mobile viewport declaration found','pitch':'the page HTML does not declare a mobile viewport'}]}}, {'sender_name':'Laabh', 'portfolio':'https://thelaabhvarma.netlify.app'})
        self.assertIn('mobile viewport', body)
        self.assertIn('https://thelaabhvarma.netlify.app', body)
        self.assertNotIn('losing', body.lower())
        self.assertNotIn('guarantee', body.lower())


if __name__ == '__main__': unittest.main()
