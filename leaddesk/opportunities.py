"""Read-only public project feeds and a local opportunity workflow."""
import ipaddress
import json
import re
import threading
from datetime import datetime, timezone
from html import unescape
from urllib.parse import urlsplit
from .common import RuleError, clean_text, normalize_url
from .network import fetch_public
from .store import now
from .opportunity_rank import rank_opportunity, validate_assessment, validate_preferences, DEFAULTS

STAGES=('new','shortlisted','applied','interview','won','rejected','dismissed')
FEEDS={
 'Freelancer websites':'https://www.freelancer.com/api/projects/0.1/projects/active/?query=website&limit=50&full_description=true&job_details=true',
 'Freelancer apps':'https://www.freelancer.com/api/projects/0.1/projects/active/?query=mobile%20app&limit=50&full_description=true&job_details=true',
 'Remotive':'https://remotive.com/api/remote-jobs?category=software-dev',
}

def plain(value,limit=16000):
    return clean_text(unescape(re.sub(r'<[^>]*>',' ',str(value or ''))),limit)

def normalize(item):
    url=normalize_url(item.get('url',''))
    host=urlsplit(url).hostname
    if host=='localhost' or host.endswith(('.local','.localhost')) or '.' not in host:raise RuleError('Use a public listing link.')
    try:address=ipaddress.ip_address(host)
    except ValueError:address=None
    if address is not None and not address.is_global:raise RuleError('Use a public listing link.')
    title=plain(item.get('title'),250)
    if not title:raise RuleError('Enter the project title.')
    return {key:plain(item.get(key),limit) or default for key,limit,default in (
        ('description',16000,''),('budget',300,'Unknown'),('location',300,'Unknown — check eligibility'),
        ('client',250,'Unknown'),('published',80,''),('kind',80,'Project — verify scope'),('skills',1000,''),
        ('source',100,'Manual'))} | {'title':title,'url':url,'source_assessment':validate_assessment(item.get('source_assessment',{}))}

def relevance(item):
    text=(item['title']+' '+item.get('skills','')).lower()
    mobile=bool(re.search(r'\b(android|ios|iphone|flutter|react native|mobile app|swift|kotlin)\b',text))
    web=bool(re.search(r'\b(website|web|frontend|front.end|backend|back.end|wordpress|shopify|react|saas|landing page|full.stack|javascript|typescript|php|django|html|css|vue|angular|svelte|nextjs|nodejs|woocommerce|webflow)\b',text))
    return 'Mobile apps' if mobile else 'Websites & web apps' if web else 'Other — review fit'

def score(item,preferences=None):
    return rank_opportunity(item,relevance(item),preferences)

def parse_feed(source,payload):
    out=[]
    if source=='Remotive':
        if not isinstance(payload.get('jobs'),list):raise RuleError('The source returned an unexpected format.')
        for job in payload['jobs'][:1000]:
            if job.get('job_type') not in ('contract','freelance'):continue
            if urlsplit(job.get('url','')).hostname not in ('remotive.com','www.remotive.com'):continue
            out.append(normalize({'title':job.get('title'),'url':job.get('url'),'description':job.get('description'),
                'budget':job.get('salary'),'location':job.get('candidate_required_location'),'client':job.get('company_name'),
                'published':job.get('publication_date'),'kind':job.get('job_type'),'skills':', '.join(job.get('tags') or []),'source':'Remotive'}))
    else:
        projects=payload.get('result',{}).get('projects')
        if not isinstance(projects,list):raise RuleError('The source returned an unexpected format.')
        for job in projects[:50]:
            if job.get('status') not in (None,'active'):continue
            seo=job.get('seo_url')
            if not seo or not re.fullmatch(r'[\w/.-]+',seo):continue
            budget=job.get('budget') or {};currency=(job.get('currency') or {}).get('code','')
            values=[str(budget.get(k)) for k in ('minimum','maximum') if budget.get(k) is not None]
            stamp=job.get('time_submitted');published=''
            if isinstance(stamp,(int,float)):
                try:published=datetime.fromtimestamp(stamp,timezone.utc).isoformat()
                except (ValueError,OSError,OverflowError):pass
            out.append(normalize({'title':job.get('title'),'url':'https://www.freelancer.com/projects/'+seo,
                'description':job.get('description') or job.get('preview_description'),'budget':(' – '.join(values)+' '+currency+(' / hour' if job.get('type')=='hourly' else ' project budget')) if values else '',
                'published':published,'kind':job.get('type') or 'Project','source':'Freelancer',
                'skills':', '.join(x.get('name','') for x in job.get('jobs',[])),
                'source_assessment':{'budget_amount':budget.get('minimum'),'currency':currency,'budget_unit':'hour' if job.get('type')=='hourly' else 'project'}}))
    return [x for x in out if relevance(x)!='Other — review fit']

class Opportunities:
    def __init__(self,store,fetch=fetch_public):
        self.store=store;self.fetch=fetch;self.lock=threading.Lock()
        with store.db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS opportunities(id INTEGER PRIMARY KEY,url TEXT UNIQUE NOT NULL,payload TEXT NOT NULL,status TEXT DEFAULT 'new',notes TEXT DEFAULT '',proposal TEXT DEFAULT '',created TEXT,updated TEXT)")
            if 'assessment' not in [row['name'] for row in c.execute('PRAGMA table_info(opportunities)')]:
                c.execute("ALTER TABLE opportunities ADD COLUMN assessment TEXT NOT NULL DEFAULT '{}'")
            c.execute('CREATE TABLE IF NOT EXISTS opportunity_preferences(id INTEGER PRIMARY KEY CHECK(id=1),payload TEXT NOT NULL)')
            c.execute('INSERT OR IGNORE INTO opportunity_preferences VALUES(1,?)',(json.dumps(DEFAULTS),))
    def preferences(self,values=None):
        with self.store.db() as c:
            current=json.loads(c.execute('SELECT payload FROM opportunity_preferences WHERE id=1').fetchone()[0])
            if values is not None:
                current=validate_preferences({**current,**values})
                c.execute('UPDATE opportunity_preferences SET payload=? WHERE id=1',(json.dumps(current),))
            return current
    def row(self,row):
        if not row:raise RuleError('Opportunity not found.')
        item=dict(row);item['assessment']=json.loads(item['assessment']);item.update(json.loads(item.pop('payload')));item['ranking']=score(item,self.preferences())
        return item
    def items(self):
        with self.store.db() as c:items=[self.row(x) for x in c.execute('SELECT * FROM opportunities')]
        return sorted(items,key=lambda x:(-x['ranking']['score'],x['url']))
    def save(self,item):
        item=normalize(item)
        with self.store.db() as c:
            c.execute('INSERT INTO opportunities(url,payload,created,updated) VALUES (?,?,?,?) ON CONFLICT(url) DO UPDATE SET payload=excluded.payload,updated=excluded.updated',(item['url'],json.dumps(item),now(),now()))
            return self.row(c.execute('SELECT * FROM opportunities WHERE url=?',(item['url'],)).fetchone())
    def edit(self,identifier,values):
        status=values.get('status')
        if status is not None and status not in STAGES:raise RuleError('Choose a supported opportunity status.')
        with self.store.db() as c:
            current=self.row(c.execute('SELECT * FROM opportunities WHERE id=?',(identifier,)).fetchone())
            if status is None:status=current['status']
            assessment=validate_assessment(values.get('assessment',current['assessment']))
            c.execute('UPDATE opportunities SET assessment=? WHERE id=?',(json.dumps(assessment),identifier))
            c.execute('UPDATE opportunities SET status=?,notes=?,proposal=?,updated=? WHERE id=?',(status,clean_text(values.get('notes',current['notes']),12000),clean_text(values.get('proposal',current['proposal']),12000),now(),identifier))
            return self.row(c.execute('SELECT * FROM opportunities WHERE id=?',(identifier,)).fetchone())
    def proposal(self,identifier):
        item=next((x for x in self.items() if x['id']==identifier),None)
        if not item:raise RuleError('Opportunity not found.')
        return (f"Hello,\n\nI’m interested in your project: {item['title']}.\n\n"
            "Before proposing a price and timeline, could you clarify the required deliverables, existing code or designs, deadline and acceptance criteria?\n\n"
            f"My portfolio: {self.store.settings()['portfolio']}\n\n"
            "I can then suggest a scoped first milestone with a clear test and handover plan.\n\nLaabh")
    def refresh(self,update=lambda *args:None):
        if not self.lock.acquire(blocking=False):raise RuleError('An opportunity refresh is already running.')
        statuses=[]
        try:
            for source,url in FEEDS.items():
                update('Reading '+source)
                key='opportunities:v1:'+source
                cached=self.store.cache_get(key,hours=6)
                if cached is None:
                    failure=self.store.cache_get(key+':failure',hours=.25)
                    if failure:statuses.append({'source':source,'status':'error','message':failure});continue
                    try:
                        response=self.fetch(url,timeout=20,max_bytes=8_000_000,restrict_origin=url)
                        if response['status']!=200:raise RuleError('Source unavailable (HTTP '+str(response['status'])+'). Try the original source or add a listing manually.')
                        payload=json.loads(response['body'])
                        cached=parse_feed(source,payload)
                        self.store.cache_put(key,cached)
                    except Exception as exc:
                        message=str(exc) if isinstance(exc,RuleError) else 'Source could not be read. Saved opportunities remain available.'
                        self.store.cache_put(key+':failure',message)
                        statuses.append({'source':source,'status':'error','message':message});continue
                for item in cached:self.save(item)
                statuses.append({'source':source,'status':'ok','count':len(cached),'message':'Cached for six hours; listings may have closed. Remotive feed is delayed by 24 hours.' if source=='Remotive' else 'Cached for six hours; verify availability on Freelancer.'})
            self.store.cache_put('opportunities:status',statuses)
            return statuses
        finally:self.lock.release()
