"""Small public-data searches and cautious, source-backed HTML observations."""
import json
import math
import re
import time
import threading
from html.parser import HTMLParser
from urllib.parse import urlsplit, urljoin, unquote, urlencode
from urllib.robotparser import RobotFileParser

from .common import RuleError, normalize_url, domain_key, valid_email, reserved_email
from .network import fetch_public, USER_AGENT
from .store import now
from .ranking import rank_lead

CITIES = {
    'London': (51.5074, -0.1278), 'Manchester': (53.4808, -2.2426),
    'New York': (40.7128, -74.0060), 'Austin': (30.2672, -97.7431),
    'Toronto': (43.6532, -79.3832), 'Vancouver': (49.2827, -123.1207),
    'Sydney': (-33.8688, 151.2093), 'Melbourne': (-37.8136, 144.9631),
    'Dubai': (25.2048, 55.2708), 'Singapore': (1.3521, 103.8198),
    'Bengaluru': (12.9716, 77.5946), 'Mumbai': (19.0760, 72.8777),
}
CATEGORIES = {
    'Home services': [('craft', 'plumber|electrician|carpenter|builder|roofer|hvac')],
    'Dental practices': [('amenity', 'dentist'), ('healthcare', 'dentist')],
    'Clinics': [('healthcare', 'clinic'), ('amenity', 'clinic')],
    'Consultants': [('office', 'consulting|financial_advisor|accountant')],
    'Property services': [('office', 'estate_agent|architect|interior_design')],
    'Hospitality': [('tourism', 'hotel|guest_house'), ('amenity', 'restaurant')],
    'All categories': [],
}
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}")
DISCOVERY_ENDPOINT = 'https://overpass.private.coffee/api/interpreter'
DISCOVERY_LOCK = threading.Lock()


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.text, self.title = [], [], []
        self.viewport, self.form, self.scripts, self.h1 = False, False, False, False
        self.hidden = 0
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ('script', 'style', 'template', 'noscript'):
            self.hidden += 1
        if tag == 'script':
            self.scripts = True
        if self.hidden:
            return
        if tag == 'title':
            self.in_title = True
        if tag == 'h1':
            self.h1 = True
        if tag == 'a' and a.get('href'):
            self.links.append(a['href'])
        if tag == 'meta' and a.get('name', '').lower() == 'viewport':
            self.viewport = 'width=device-width' in a.get('content', '').lower().replace(' ', '')
        if tag == 'form':
            self.form = True

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'template', 'noscript'):
            self.hidden = max(0, self.hidden - 1)
        if tag == 'title':
            self.in_title = False

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)
            if self.in_title:
                self.title.append(data)


def inspect_html(html, url):
    p = Page()
    p.feed(html)
    text = ' '.join(' '.join(p.text).split())
    contact_links = []
    emails = []
    contact_route = p.form
    booking = False
    for link in p.links:
        if link.lower().startswith('mailto:'):
            emails.extend(EMAIL.findall(unquote(link.split('?', 1)[0][7:])))
            contact_route = True
        elif link.lower().startswith(('tel:', 'https://wa.me/', 'https://api.whatsapp.com/')):
            contact_route = True
        full = urljoin(url, link)
        if urlsplit(full).scheme in ('http', 'https'):
            if any(x in link.lower() for x in ('book', 'appointment', 'calendly', 'schedule')):
                booking = True
                contact_route = True
            if domain_key(full) == domain_key(url) and any(x in urlsplit(full).path.lower() for x in ('contact', 'get-in-touch', 'enquir')):
                contact_route = True
                if full not in contact_links:
                    contact_links.append(full)
    emails += EMAIL.findall(text)
    emails = sorted(set(x.lower().rstrip('.') for x in emails if valid_email(x) and not reserved_email(x)))
    if emails:
        contact_route = True
    limited = p.scripts and len(text) < 120
    issues = []
    if not limited:
        if not p.viewport:
            issues.append({'code': 'viewport', 'title': 'Mobile viewport declaration not found', 'detail': 'The downloaded HTML does not declare width=device-width. This is a basic mobile-readiness signal, not a visual layout test.', 'source': url, 'pitch': 'the page HTML does not declare a mobile viewport; I would check how it behaves on phones'})
        if not contact_route:
            issues.append({'code': 'contact', 'title': 'No clear enquiry route detected', 'detail': 'No form, contact-page link, telephone link or email was detected in the downloaded homepage HTML. Check the live page before using this finding.', 'source': url, 'pitch': 'I could not find a clear enquiry route in the homepage HTML I checked'})
        if not ''.join(p.title).strip():
            issues.append({'code': 'title', 'title': 'Page title not found', 'detail': 'The downloaded HTML has no non-empty title element.', 'source': url, 'pitch': 'the homepage HTML does not include a page title'})
        if urlsplit(url).scheme == 'http':
            issues.append({'code': 'https', 'title': 'Page was served over HTTP', 'detail': 'This check ended at an unencrypted HTTP address. HTTPS availability has not been independently verified.', 'source': url, 'pitch': 'the website address I checked served its page over HTTP'})
    return {'title': ''.join(p.title).strip()[:200], 'text_length': len(text), 'limited': limited,
            'emails': emails, 'contact_links': contact_links[:2], 'has_booking': booking,
            'has_contact': bool(contact_route), 'issues': issues}


def audit_site(website, category='', fetch=fetch_public):
    website = normalize_url(website)
    p = urlsplit(website)
    origin = p.scheme + '://' + p.netloc
    result = {'status': 'unavailable', 'checked_at': now(), 'pages': [], 'issues': [], 'contacts': [],
              'score': 0, 'score_parts': [], 'notes': [], 'budget': 'Unknown', 'roi': 'Not measured'}
    try:
        robots = fetch(origin + '/robots.txt', timeout=8, restrict_domain=domain_key(website))
        if robots['status'] in (401, 403, 429) or robots['status'] >= 500:
            result.update(status='skipped', notes=['The site could not provide crawl permission. Review it manually.'])
            return result
        rp = RobotFileParser()
        rp.parse(robots['body'].decode('utf-8', errors='replace').splitlines() if robots['status'] == 200 else [])
        if not rp.can_fetch(USER_AGENT, website):
            result.update(status='skipped', notes=['This site disallows this automated check in robots.txt.'])
            return result
        policies = {origin: rp}
        def crawl_allowed(target):
            target_parts = urlsplit(target)
            target_origin = target_parts.scheme + '://' + target_parts.netloc
            if target_origin not in policies:
                other = fetch(target_origin + '/robots.txt', timeout=8, restrict_domain=domain_key(website))
                if other['status'] not in (200, 404, 410):
                    return False
                policy = RobotFileParser()
                policy.parse(other['body'].decode('utf-8', errors='replace').splitlines() if other['status'] == 200 else [])
                policies[target_origin] = policy
            return policies[target_origin].can_fetch(USER_AGENT, target)
        response = fetch(website, timeout=10, restrict_domain=domain_key(website), before_request=crawl_allowed)
        result['pages'].append({'url': response['url'], 'status': response['status']})
        if response['status'] != 200:
            result['notes'].append(f"The website returned HTTP {response['status']}. This may be temporary or an automated-access restriction.")
            return result
        content_type = response.get('headers', {}).get('content-type', 'text/html').lower()
        if 'html' not in content_type:
            result['notes'].append('This address did not return an HTML page.')
            return result
        main = inspect_html(response['body'].decode('utf-8', errors='replace'), response['url'])
        result.update(status='limited' if main['limited'] else 'checked', title=main['title'], issues=main['issues'])
        result['contacts'] = [{'email': x, 'source': response['url']} for x in main['emails']]
        if main['limited']:
            result['notes'].append('This page appears to need JavaScript. The HTML-only check cannot assess its rendered design or contact options.')
        crawl_delay = min(max(rp.crawl_delay(USER_AGENT) or 1, 1), 10)
        for link in main['contact_links']:
            if not rp.can_fetch(USER_AGENT, link) or (rp.crawl_delay(USER_AGENT) or 0) > 10:
                continue
            time.sleep(crawl_delay)
            try:
                page = fetch(link, timeout=8, restrict_domain=domain_key(website), before_request=crawl_allowed)
                result['pages'].append({'url': page['url'], 'status': page['status']})
                if page['status'] == 200:
                    details = inspect_html(page['body'].decode('utf-8', errors='replace'), page['url'])
                    known = {x['email'] for x in result['contacts']}
                    result['contacts'] += [{'email': x, 'source': page['url']} for x in details['emails'] if x not in known]
            except Exception:
                result['notes'].append('A contact page could not be checked.')
        fit = 25 if category in CATEGORIES and category != 'All categories' else 10
        opportunity = min(45, sum({'contact': 22, 'viewport': 12, 'title': 6, 'https': 8}.get(i['code'], 0) for i in result['issues']))
        contact = 15 if result['contacts'] else 0
        verified = 15 if result['status'] == 'checked' else 0
        result['score_parts'] = [{'label': 'Business category fit (estimate)', 'value': fit, 'max': 25},
                                 {'label': 'Observed website opportunity', 'value': opportunity, 'max': 45},
                                 {'label': 'Published email found', 'value': contact, 'max': 15},
                                 {'label': 'Readable website verified', 'value': verified, 'max': 15}]
        result['score'] = fit + opportunity + contact + verified
        result['notes'].append('Score ranks research priorities. It does not confirm buying intent, affordability or additional sales.')
    except Exception as exc:
        if isinstance(exc, RuleError) and 'robots.txt' in str(exc):
            result['status'] = 'skipped'
        result['notes'].append(str(exc) if isinstance(exc, RuleError) else 'The website could not be reached for this check. Try again or review it manually.')
    return result


def resolve_area(city=None, latitude=None, longitude=None, radius_km=10):
    if city and (latitude is not None or longitude is not None):
        raise RuleError('Choose either a city shortcut or a map location, not both.')
    if city:
        if city not in CITIES:raise RuleError('Choose an available city or a point on the map.')
        latitude,longitude=CITIES[city]
    try:
        if isinstance(latitude,bool) or isinstance(longitude,bool) or latitude is None or longitude is None:raise ValueError()
        latitude,longitude,radius_km=float(latitude),float(longitude),float(radius_km)
        if not all(math.isfinite(x) for x in (latitude,longitude,radius_km)) or not -90<=latitude<=90 or not -180<=longitude<=180 or not 1<=radius_km<=25:raise ValueError()
    except (ValueError,TypeError):
        raise RuleError('Use valid latitude/longitude and a radius between 1 and 25 km.') from None
    return {'latitude':latitude,'longitude':longitude,'radius_km':radius_km,'city':city or ''}


def distance_metres(lat1,lon1,lat2,lon2):
    a,b=math.radians(lat1),math.radians(lat2)
    term=min(1,max(0,math.sin((b-a)/2)**2+math.cos(a)*math.cos(b)*math.sin(math.radians(lon2-lon1)/2)**2))
    return 6371008.8*2*math.atan2(math.sqrt(term),math.sqrt(1-term))


def build_query(city, category, *, latitude=None, longitude=None, radius_km=10):
    if category not in CATEGORIES:raise RuleError('Choose a supported business category.')
    area=resolve_area(city,latitude,longitude,radius_km)
    groups=[v for k,v in CATEGORIES.items() if k!='All categories'] if category=='All categories' else [CATEGORIES[category]]
    per_group=500//len(groups)
    loc=f"around:{area['radius_km']*1000:g},{area['latitude']:g},{area['longitude']:g}"
    statements=[]
    for selectors in groups:
        clauses=''.join(f'nwr["{key}"~"^({value})$"]["name"]({loc});' for key,value in selectors)
        statements.append('('+clauses+f');out body center {per_group};')
    return '[out:json][timeout:20][maxsize:67108864];'+''.join(statements)


def classify(tags):
    for category,selectors in CATEGORIES.items():
        if category!='All categories' and any(re.fullmatch(value,str(tags.get(key,''))) for key,value in selectors):return category
    return 'Other'


def parse_osm(data, city, category, limit=50, *, latitude=None, longitude=None, radius_km=10, known=None):
    out,seen=[],set()
    area=resolve_area(latitude=latitude,longitude=longitude,radius_km=radius_km) if latitude is not None or longitude is not None else None
    social_hosts=('facebook.com','instagram.com','linkedin.com','twitter.com','x.com','tiktok.com','youtube.com')
    for item in data.get('elements',[]):
        tags=item.get('tags',{})
        if not tags.get('name') or item.get('type') not in ('node','way','relation') or not isinstance(item.get('id'),int):continue
        identity=f"{item['type']}:{item['id']}"
        if identity in seen:continue
        seen.add(identity)
        previous=(known or {}).get(identity,{})
        if previous.get('blocked') or previous.get('replied'):continue
        centre=item.get('center') or item
        try:
            lat,lon=float(centre['lat']),float(centre['lon'])
            if not math.isfinite(lat) or not math.isfinite(lon) or not -90<=lat<=90 or not -180<=lon<=180:raise ValueError()
        except (KeyError,TypeError,ValueError):lat,lon=None,None
        distance=distance_metres(area['latitude'],area['longitude'],lat,lon) if area and lat is not None else None
        if area and (distance is None or distance>area['radius_km']*1000+.01):continue
        website,social_url,status='','','no_website_listed'
        raw=tags.get('website') or tags.get('contact:website') or tags.get('url')
        if raw:
            try:
                normalized=normalize_url(raw);host=domain_key(normalized)
                if any(host==x or host.endswith('.'+x) for x in social_hosts):social_url,status=normalized,'social_only'
                else:website,status=normalized,'website'
            except RuleError:pass
        if not website and not social_url:
            for platform in ('facebook','instagram','linkedin','twitter','x','tiktok','youtube'):
                raw=tags.get('contact:'+platform) or tags.get(platform)
                if not raw:continue
                try:
                    normalized=normalize_url(raw);host=domain_key(normalized)
                    if any(host==x or host.endswith('.'+x) for x in social_hosts):
                        social_url,status=normalized,'social_only'
                        break
                except RuleError:pass
        source=f"https://www.openstreetmap.org/{item['type']}/{item['id']}"
        email=str(tags.get('email') or tags.get('contact:email') or '').strip().lower()
        if not valid_email(email) or reserved_email(email):email=''
        phone=str(tags.get('phone') or tags.get('contact:phone') or '').strip()[:100]
        lead={'name':str(tags['name'])[:200],'website':website,'website_status':status,'social_url':social_url,'category':classify(tags),'city':city or '',
              'email':email,'phone':phone,'source_key':identity,'latitude':lat,'longitude':lon,'source_url':source,
              'contact_source':source if email else '','phone_source':source if phone else '','distance_m':distance}
        effective={**lead,'email':previous.get('email') or email,'phone':previous.get('phone') or phone}
        if previous.get('website')==website:effective['audit']=previous.get('audit',{})
        lead['opportunity']=rank_lead(effective)
        out.append(lead)
        if len(out)>=500:break
    out.sort(key=lambda x:(-x['opportunity']['score'],x['distance_m'] if x['distance_m'] is not None else float('inf'),x['source_key']))
    return out[:min(max(int(limit),1),50)]


def discover(city, category, limit=50, store=None, connection=None, *, latitude=None, longitude=None, radius_km=10, current=None):
    from .discovery import Discovery
    area=resolve_area(city,latitude,longitude,radius_km)
    query=build_query(None,category,latitude=area['latitude'],longitude=area['longitude'],radius_km=area['radius_km'])
    key='osm:map-v1:'+json.dumps([area['latitude'],area['longitude'],area['radius_km'],category],separators=(',',':'))
    payload=store.cache_get(key) if store else None
    cached=payload is not None
    if payload is None:
        with DISCOVERY_LOCK:
            if current and not current():return [],False
            payload=store.cache_get(key) if store else None
            if payload is None:
                connection=connection or Discovery(store,fetch=fetch_public)
                payload=connection.request(query)
                if store:store.cache_put(key,payload)
            else:cached=True
    known={lead['source_key']:lead for lead in store.leads()} if store else None
    return parse_osm(payload,area['city'],category,limit,latitude=area['latitude'],longitude=area['longitude'],radius_km=area['radius_km'],known=known),cached
