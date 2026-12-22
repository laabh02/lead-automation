"""Local HTTP app, bounded background jobs and user-facing actions."""
import csv
import base64
import binascii
import io
import json
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .common import RuleError, valid_email
from .store import Store, now
from .research import CITIES, CATEGORIES, audit_site, discover, resolve_area
from .outreach import compose
from .discovery import Discovery
from . import mail
from .opportunities import Opportunities, STAGES

ROOT = Path(__file__).resolve().parents[1]


class Jobs:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='lead-desk')
        self.lock = threading.Lock()
        self.items = {}
        self.futures = {}

    def submit(self, title, work, group=None):
        with self.lock:
            if group:
                for old in self.items.values():
                    if old.get('group')==group and old['status']=='queued':
                        old.update(status='superseded',message='A newer location was selected.')
                        future=self.futures.get(old['id'])
                        if future:future.cancel()
            if not group and sum(x['status'] in ('queued', 'running') for x in self.items.values()) >= 4:
                raise RuleError('Four tasks are already queued. Wait for one to finish.')
            if len(self.items) >= 40:
                for key in list(self.items):
                    if self.items[key]['status'] not in ('queued', 'running'):
                        del self.items[key]
                        self.futures.pop(key,None)
                        break
            jid = secrets.token_hex(8)
            self.items[jid] = {'id': jid, 'title': title, 'status': 'queued', 'message': 'Waiting to start', 'created': now(), 'progress': 0, 'total': 0,'group':group}
        def update(message, progress=0, total=0):
            with self.lock:
                self.items[jid].update(message=message, progress=progress, total=total)
        def runner():
            with self.lock:
                if self.items[jid]['status']=='superseded':return
                self.items[jid]['status'] = 'running'
            try:
                result = work(update)
                with self.lock:
                    self.items[jid].update(status='done', message=result or 'Finished')
            except Exception as exc:
                with self.lock:
                    self.items[jid].update(status='error', message=str(exc) if isinstance(exc, RuleError) else 'This task could not finish. Try again or use a manual import.')
        self.futures[jid]=self.pool.submit(runner)
        return jid

    def snapshot(self):
        with self.lock:
            return [dict(x) for x in reversed(list(self.items.values()))]


class Application:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.store = Store(self.data_dir / 'leaddesk.db')
        self.secret_path = self.data_dir / 'gmail.secret'
        self.discovery = Discovery(self.store, self.data_dir / 'discovery.secret')
        self.token = secrets.token_urlsafe(32)
        self.jobs = Jobs()
        self.map_lock=threading.Lock()
        self.audit_lock=threading.Lock()
        self.auditing=set()
        self.opportunities=Opportunities(self.store)

    def connected(self):
        try:
            mail.load_credentials(self.secret_path, self.store.settings()['sender'])
            return True
        except RuleError:
            return False

    def state(self):
        drafts = self.store.drafts()
        for d in drafts:
            approval = d.pop('approval_hash', '')
            d['send_token'] = approval if d['status'] == 'approved' else ''
        return {'leads': self.store.leads(), 'drafts': drafts, 'events': self.store.activity(),
                'settings': self.store.settings(), 'connected': self.connected(), 'token': self.token,
                'cities': list(CITIES), 'categories': list(CATEGORIES), 'jobs': self.jobs.snapshot(),
                'discovery': self.discovery.status(), 'city_locations': CITIES, 'latest_search': self.store.latest_search()}

    def audit_work(self, ids, search_id=None):
        def work(update):
            checked = 0
            for index, lead_id in enumerate(ids):
                if search_id and not self.search_current(search_id):break
                lead = self.store.lead(lead_id)
                if lead['demo'] or not lead['website'] or lead['website_status']!='website' or lead['blocked'] or lead['replied']:
                    continue
                with self.audit_lock:
                    if lead_id in self.auditing:continue
                    self.auditing.add(lead_id)
                update('Checking ' + lead['name'], index, len(ids))
                try:
                    result=audit_site(lead['website'], lead['category'])
                    result.setdefault('checked_at',now())
                    saved=self.store.save_audit(lead_id,result,expected_website=lead['website'])
                    if saved['website']!=lead['website']:continue
                finally:
                    with self.audit_lock:self.auditing.discard(lead_id)
                checked += 1
                if search_id:
                    previous=self.store.search(search_id)['checked_count']
                    self.store.update_search(search_id,checked_count=previous+1)
            update('Finished website checks', len(ids), len(ids))
            return f'Checked {checked} website(s). Open each business to review evidence and limitations.'
        return work

    def search_current(self,identifier):
        latest=self.store.latest_search()
        return bool(latest and latest['id']==identifier and latest['status']!='superseded')

    def unchecked_websites(self,search_id):
        from datetime import datetime,timezone,timedelta
        found=self.store.search(search_id)
        candidates=[]
        for lead_id in found['lead_ids']:
            lead=self.store.lead(lead_id)
            if not lead['website'] or lead['website_status']!='website' or lead['demo'] or lead['blocked'] or lead['replied']:continue
            checked=lead['audit'].get('checked_at')
            try:
                if checked and datetime.fromisoformat(checked)>datetime.now(timezone.utc)-timedelta(hours=24):continue
            except (ValueError,TypeError):pass
            candidates.append(lead_id)
        return candidates[:20]

    def sample(self):
        samples = [
            ('Northline Renovations', 'northline.example', 'Home services', 'London', ['contact', 'viewport']),
            ('Harbour Dental Studio', 'harbourdental.example', 'Dental practices', 'Sydney', ['viewport']),
            ('Forma Property Advisors', 'formaproperty.example', 'Property services', 'Toronto', ['title']),
        ]
        for name, domain, cat, city, codes in samples:
            lead = self.store.add_lead(name, 'https://' + domain, cat, city, 'hello@' + domain, demo=True, contact_source='Fictional sample contact')
            issues = []
            fixtures = {
                'contact': ('No clear enquiry route detected', 'I could not find a clear enquiry route in the homepage HTML I checked'),
                'viewport': ('Mobile viewport declaration not found', 'the page HTML does not declare a mobile viewport; I would check how it behaves on phones'),
                'title': ('Page title not found', 'the homepage HTML does not include a page title'),
            }
            for code in codes:
                title, pitch = fixtures[code]
                issues.append({'code': code, 'title': title, 'pitch': pitch, 'detail': 'Fictional finding to demonstrate the workflow. No real business was checked.', 'source': ''})
            score = {'Northline Renovations': 89, 'Harbour Dental Studio': 67, 'Forma Property Advisors': 61}[name]
            self.store.save_audit(lead['id'], {'status': 'sample', 'checked_at': now(), 'score': score, 'issues': issues, 'contacts': [], 'pages': [], 'score_parts': [], 'notes': ['Fictional sample. These findings, contacts and scores are for practice only.'], 'budget': 'Unknown', 'roi': 'Not measured'})

    def action(self, action, data):
        s = self.store
        if action=='opportunity-refresh':
            def refresh(update):
                results=self.opportunities.refresh(update)
                failures=sum(x['status']=='error' for x in results)
                return f'Refresh finished. {failures} source(s) unavailable; review source status below.'
            return {'job_id':self.jobs.submit('Find website and app work',refresh)}
        if action=='opportunity-add':
            return {'opportunity':self.opportunities.save({**data,'source':'Manual'})}
        if action=='opportunity-edit':
            return {'opportunity':self.opportunities.edit(int(data['id']),data)}
        if action=='opportunity-preferences':
            return {'preferences':self.opportunities.preferences(data)}
        if action=='opportunity-proposal':
            return {'proposal':self.opportunities.proposal(int(data['id']))}
        if action in ('send','connect','sync'):
            raise RuleError('Cold outreach has been retired. Review opportunities and apply on their original source.')
        if action == 'sample':
            self.sample()
            return {'message': 'Three fictional sample leads added. They cannot receive live emails.'}
        if action == 'add':
            lead = s.add_lead(data.get('name', ''), data.get('website', ''), data.get('category', ''), data.get('city', ''), data.get('email', ''), contact_source='Manually entered' if data.get('email') else '')
            jid = self.jobs.submit('Check website', self.audit_work([lead['id']])) if data.get('audit', True) and not lead['demo'] else None
            return {'lead': lead, 'job_id': jid}
        if action == 'contact':
            return {'lead': s.set_contact(int(data['lead_id']), data.get('email', ''))}
        if action == 'import':
            text = str(data.get('csv', ''))
            if len(text) > 500_000:
                raise RuleError('Import up to 200 rows in a CSV smaller than 500 KB.')
            reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')))
            if not reader.fieldnames or 'website' not in [x.lower().strip() for x in reader.fieldnames if x]:
                raise RuleError('The CSV needs a website column. Optional columns: name, email, city, category.')
            existing = len(s.leads())
            errors = []
            rows = list(reader)
            if len(rows) > 200:
                raise RuleError('Import no more than 200 rows at once.')
            for i, row in enumerate(rows, start=2):
                r = {k.lower().strip(): v for k, v in row.items() if k}
                try:
                    s.add_lead(r.get('name', ''), r.get('website', ''), r.get('category', ''), r.get('city', ''), r.get('email', ''), contact_source='Imported CSV' if r.get('email') else '')
                except RuleError as exc:
                    errors.append(f'Row {i}: {exc}')
            return {'added': len(s.leads()) - existing, 'errors': errors[:20], 'message': 'Imported links are ready for website checks.'}
        if action == 'discover':
            category=data.get('category','All categories')
            if category not in CATEGORIES:raise RuleError('Choose a supported business category.')
            area=resolve_area(data.get('city'),data.get('latitude'),data.get('longitude'),data.get('radius_km',10))
            try:limit=int(data.get('limit',50))
            except (TypeError,ValueError):raise RuleError('Choose between 1 and 50 businesses.') from None
            if not 1<=limit<=50:raise RuleError('Choose between 1 and 50 businesses.')
            if self.discovery.provider()=='nextgis' and not self.discovery.status()['connected']:
                raise RuleError('Connect your free NextGIS key in Settings → Lead discovery before searching.')
            search=s.create_search({**area,'category':category,'limit':limit})
            identifier=search['id']
            def work(update):
                with self.map_lock:
                    if not self.search_current(identifier):return 'A newer location was selected; this search was replaced.'
                    s.update_search(identifier,status='running',message='Finding businesses near the selected point')
                    update('Searching '+category.lower()+' near the selected point')
                    try:
                        found,cached=discover(None,category,limit,s,connection=self.discovery,
                                              latitude=area['latitude'],longitude=area['longitude'],radius_km=area['radius_km'],
                                              current=lambda:self.search_current(identifier))
                        if not self.search_current(identifier):return 'A newer location was selected; this search was replaced.'
                        before=len(s.leads())
                        for candidate in found:
                            lead=s.add_lead(**candidate)
                            if not lead['blocked'] and not lead['replied']:
                                s.attach_search_lead(identifier,lead['id'],candidate.get('distance_m'))
                        count=len(s.search(identifier)['lead_ids'])
                        s.update_search(identifier,message=f'Saved {count} businesses. Checking up to 20 websites.')
                        self.audit_work(self.unchecked_websites(identifier),identifier)(update)
                        if not self.search_current(identifier):return 'Earlier results saved; checks stopped for the newer location.'
                        added=len(s.leads())-before
                        message=f'Found {count} businesses; added {added} new records. Checked {s.search(identifier)["checked_count"]} websites.'
                        if not count:message='No matching businesses were found in this area. Try another radius or category.'
                        if cached:message+=' Discovery results were reused from the 24-hour cache.'
                        s.update_search(identifier,status='done',message=message)
                        return message
                    except Exception as exc:
                        s.update_search(identifier,status='error',message=str(exc) if isinstance(exc,RuleError) else 'The search could not finish. Saved results remain available.')
                        raise
            jid=self.jobs.submit('Find nearby potential clients',work,group='map-discovery')
            s.update_search(identifier,job_id=jid)
            return {'job_id':jid,'search_id':identifier}
        if action=='search-next':
            identifier=str(data.get('search_id',''))
            with s.lock:
                search=s.search(identifier)
                if not self.search_current(identifier):raise RuleError('Select the latest search before checking more websites.')
                if search['status'] in ('queued','running'):raise RuleError('Wait for the current batch of website checks to finish.')
                ids=self.unchecked_websites(identifier)
                if not ids:raise RuleError('All available websites in this search have already been checked recently.')
                s.update_search(identifier,status='running',message='Checking the next websites')
            def more(update):
                with self.map_lock:
                    try:
                        message=self.audit_work(ids,identifier)(update)
                        s.update_search(identifier,status='done',message=message)
                        return message
                    except Exception:
                        s.update_search(identifier,status='error',message='The website checks could not finish.')
                        raise
            try:jid=self.jobs.submit('Check next websites',more,group='map-audit')
            except Exception:
                s.update_search(identifier,status='error',message='The check could not be queued. Try again.')
                raise
            s.update_search(identifier,job_id=jid)
            return {'job_id':jid,'search_id':identifier}
        if action == 'audit':
            ids = list(dict.fromkeys(int(x) for x in data.get('ids', [])))[:20]
            if not ids:
                raise RuleError('Select at least one business to check.')
            return {'job_id': self.jobs.submit('Check websites', self.audit_work(ids))}
        if action == 'draft':
            lead = s.lead(int(data['lead_id']))
            parent = data.get('parent_id')
            subject, body = compose(lead, s.settings(), bool(parent))
            return {'draft': s.draft(lead['id'], subject, body, int(parent) if parent else None)}
        if action == 'edit':
            return {'draft': s.edit_draft(int(data['id']), str(data.get('recipient', '')), str(data.get('subject', '')), str(data.get('body', '')))}
        if action == 'approve':
            items = data.get('items', [])
            if not items or len(items) > 20:
                raise RuleError('Review between 1 and 20 messages at once.')
            # Validate every item inside one outer transaction/lock before mutating.
            with s.lock:
                for item in items:
                    d = s.get_draft(int(item['id']))
                    if d['status'] != 'draft' or d['revision'] != int(item['revision']):
                        raise RuleError('A message changed. Reopen the review before approving.')
                    with s.db() as c:
                        s._can_contact(c, d, s.settings())
                for item in items:
                    s.approve(int(item['id']), int(item['revision']))
            return {'approved': len(items)}
        if action == 'revoke':
            return {'draft': s.revoke(int(data['id']))}
        if action == 'send':
            items = data.get('items', [])
            if not items or len(items) > 20:
                raise RuleError('Select 1 to 20 approved messages.')
            with s.lock:
                settings = s.settings()
                if data.get('mode') != settings['mode']:
                    raise RuleError('Sending mode changed. Review the messages in the current mode.')
                snapshots = {}
                for item in items:
                    draft_id = int(item['id'])
                    d = s.get_draft(draft_id)
                    if d['status'] != 'approved' or d['revision'] != int(item['revision']) or not item.get('send_token') or d['approval_hash'] != item['send_token']:
                        raise RuleError('An approval changed. Review the exact messages again before sending.')
                    snapshots[draft_id] = {key: d[key] for key in ('revision', 'approval_hash', 'mode', 'sender')}
                if settings['mode'] == 'live':
                    mail.load_credentials(self.secret_path, settings['sender'])
            ids = list(snapshots)
            def work(update):
                done = 0
                for i, draft_id in enumerate(ids):
                    update(f"{'Simulating' if settings['mode'] == 'simulation' else 'Sending'} message {i+1} of {len(ids)}", i, len(ids))
                    def transport(payload):
                        password = mail.load_credentials(self.secret_path, payload['sender'])
                        return mail.send_message(payload, password)
                    result = s.deliver(draft_id, transport, expected=snapshots[draft_id])
                    done += 1
                    if result['status'] == 'uncertain':
                        raise RuleError('Sending paused because delivery is uncertain. Check Gmail Sent before taking further action.')
                    if settings['mode'] == 'live' and i < len(ids) - 1:
                        time.sleep(3)
                update('Finished', done, len(ids))
                return f'{done} message(s) simulated. No emails were sent.' if settings['mode'] == 'simulation' else f'Gmail accepted {done} approved email(s). Delivery to the inbox is not confirmed.'
            return {'job_id': self.jobs.submit('Simulate emails' if settings['mode'] == 'simulation' else 'Send approved emails', work)}
        if action == 'block':
            return {'lead': s.suppress(int(data['lead_id']))}
        if action == 'reply':
            return {'lead': s.mark_reply(int(data['lead_id']))}
        if action == 'settings':
            return {'settings': s.set_settings(data)}
        if action == 'discovery-connect':
            status = self.discovery.connect(data.get('connection', ''))
            return {'discovery': status, 'message': 'Discovery connection verified and encrypted locally. You can now search for leads.'}
        if action == 'discovery-disconnect':
            return {'discovery': self.discovery.disconnect(), 'message': 'The saved discovery key was removed. Public-source mode is active.'}
        if action == 'connect':
            sender = s.settings()['sender']
            password = ''.join(str(data.get('password', '')).split())
            if not password:
                password = mail.load_credentials(self.secret_path, sender)
            if len(password) != 16 or not password.isalpha():
                raise RuleError('Use a 16-letter Google app password, not your normal Gmail password.')
            mail.test_login(sender, password)
            mail.save_credentials(self.secret_path, sender, password)
            return {'message': 'Gmail connected and encrypted for your Windows account. No email was sent.'}
        if action == 'disconnect':
            with s.lock:
                self.secret_path.unlink(missing_ok=True)
                s.set_settings({'mode': 'simulation'})
            return {'message': 'Gmail disconnected. Simulation mode is active.'}
        if action == 'sync':
            password = mail.load_credentials(self.secret_path, s.settings()['sender'])
            def work(update):
                update('Checking recent Gmail inbox headers for replies')
                count = mail.sync_replies(s, password)
                return f'Recorded {count} reply/replies. Checked up to 200 recent inbox messages from the last 60 days.'
            return {'job_id': self.jobs.submit('Check replies', work)}
        raise RuleError('This action is not available.')

    def export(self):
        output = io.StringIO(newline='')
        writer = csv.writer(output)
        writer.writerow(['name', 'website', 'email', 'category', 'city', 'score', 'status', 'source_url', 'contact_source', 'sample'])
        def safe(value):
            text = str(value or '')
            return "'" + text if text.lstrip().startswith(('=', '+', '-', '@', '\t', '\r', '\n')) else text
        for lead in self.store.leads():
            status = 'blocked' if lead['blocked'] else 'replied' if lead['replied'] else lead['audit'].get('status', 'unchecked')
            writer.writerow([safe(lead.get(k, '')) for k in ('name', 'website', 'email', 'category', 'city', 'score')] + [status, safe(lead['source_url']), safe(lead['contact_source']), 'yes' if lead['demo'] else 'no'])
        return output.getvalue().encode('utf-8-sig')


class Handler(BaseHTTPRequestHandler):
    server_version = 'LeadDesk/1.0'

    def log_message(self, *args):
        pass

    def authenticated(self):
        if self.server.hosted is None:
            return True
        try:
            scheme, encoded = self.headers.get('Authorization', '').split(' ', 1)
            if scheme.lower() != 'basic':
                return False
            supplied = base64.b64decode(encoded, validate=True)
            expected = ('leaddesk:' + self.server.hosted['password']).encode('utf-8')
            return secrets.compare_digest(supplied, expected)
        except (ValueError, binascii.Error):
            return False

    def require_auth(self):
        if self.authenticated():
            return True
        self.respond(401, {'error': 'Sign in to your private Lead Desk.'},
                     extra={'WWW-Authenticate': 'Basic realm="Lead Desk", charset="UTF-8"'})
        return False

    def allowed(self, mutate=False):
        port = self.server.server_address[1]
        if self.server.hosted is not None:
            hosts = {self.server.hosted['hostname']}
            origins = {'https://' + self.server.hosted['hostname']}
        else:
            hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            origins = {f'http://{host}' for host in hosts}
        if self.headers.get('Host') not in hosts:
            return False
        origin = self.headers.get('Origin')
        if origin and origin not in origins:
            return False
        if mutate and not secrets.compare_digest(self.headers.get('X-LeadDesk-Token', ''), self.server.app.token):
            return False
        return True

    def respond(self, status, body, kind='application/json; charset=utf-8', extra=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if self.server.hosted is not None and path == '/healthz':
            return self.respond(200, {'status': 'ok'})
        if not self.require_auth():
            return
        if not self.allowed():
            return self.respond(403, {'error': 'Open this app using its configured address.'})
        if self.server.hosted is not None and path not in {
            '/', '/opportunities.js', '/opportunities.css', '/api/opportunity-state', '/api/jobs'
        }:
            return self.respond(404, {'error': 'Page not found.'})
        if path == '/api/state':
            return self.respond(200, self.server.app.state())
        if path == '/api/opportunity-state':
            app=self.server.app
            return self.respond(200,{'token':app.token,'items':app.opportunities.items(),'preferences':app.opportunities.preferences(),'stages':STAGES,'sources':app.store.cache_get('opportunities:status') or [],'jobs':app.jobs.snapshot()})
        if path == '/api/jobs':
            return self.respond(200, {'jobs': self.server.app.jobs.snapshot()})
        if path.startswith('/api/search/'):
            try:return self.respond(200,self.server.app.store.search(path.removeprefix('/api/search/')))
            except RuleError as exc:return self.respond(404,{'error':str(exc)})
        if path == '/api/export':
            return self.respond(200, self.server.app.export(), 'text/csv; charset=utf-8', {'Content-Disposition': 'attachment; filename="lead-desk.csv"'})
        files = {'/': ('opportunities.html', 'text/html; charset=utf-8'), '/opportunities.js':('opportunities.js','text/javascript; charset=utf-8'),'/opportunities.css':('opportunities.css','text/css; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'), '/style.css': ('style.css', 'text/css; charset=utf-8'),'/map.js':('map.js','text/javascript; charset=utf-8'),'/map.css':('map.css','text/css; charset=utf-8')}
        if path.startswith('/vendor/leaflet/'):
            file=(ROOT/'static'/path.lstrip('/')).resolve()
            if file.is_relative_to((ROOT/'static'/'vendor'/'leaflet').resolve()) and file.is_file():
                kind={'.js':'text/javascript','.css':'text/css','.png':'image/png','.gif':'image/gif'}.get(file.suffix,'text/plain')
                return self.respond(200,file.read_bytes(),kind)
            return self.respond(404,{'error':'Map asset not found.'})
        if path in files:
            file, kind = files[path]
            try:
                return self.respond(200, (ROOT / 'static' / file).read_bytes(), kind)
            except FileNotFoundError:
                return self.respond(503, {'error': 'The interface is not installed yet.'})
        return self.respond(404, {'error': 'Page not found.'})

    def do_POST(self):
        if not self.require_auth():
            return
        if not self.allowed(mutate=True):
            return self.respond(403, {'error': 'This action needs the current local app session. Refresh the page.'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length < 0 or length > 1_000_000:
                raise RuleError('This request is too large.')
            if not self.headers.get('Content-Type', '').startswith('application/json'):
                raise RuleError('This action needs a JSON request.')
            data = json.loads(self.rfile.read(length) or '{}')
            if not isinstance(data, dict):
                raise RuleError('This request was not understood.')
            path = urlsplit(self.path).path
            if self.server.hosted is not None and path not in {
                '/api/opportunity-refresh', '/api/opportunity-add', '/api/opportunity-edit',
                '/api/opportunity-preferences', '/api/opportunity-proposal'
            }:
                return self.respond(404, {'error': 'Action not available in hosted mode.'})
            if not path.startswith('/api/'):
                return self.respond(404, {'error': 'Action not found.'})
            result = self.server.app.action(path.removeprefix('/api/'), data)
            return self.respond(200, result)
        except (RuleError, ValueError, KeyError, TypeError) as exc:
            message = str(exc) if isinstance(exc, RuleError) else 'Some details are missing or invalid. Check the form and try again.'
            return self.respond(400, {'error': message})
        except Exception:
            return self.respond(500, {'error': 'The action could not finish. Your saved leads are still available. Refresh and try again.'})


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True


def create_server(data_dir=None, port=8765, *, public_hostname=None, password=None):
    hosted = public_hostname is not None or password is not None
    if hosted and (not public_hostname or not password or len(password) < 20):
        raise ValueError('Hosted mode requires a hostname and a strong password of at least 20 characters.')
    server = LocalServer(('0.0.0.0' if hosted else '127.0.0.1', port), Handler)
    server.hosted = {'hostname': public_hostname, 'password': password} if hosted else None
    server.app = Application(data_dir or ROOT / 'data')
    return server
