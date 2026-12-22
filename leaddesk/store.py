"""SQLite records and the message-approval state machine.

The transport runs only after a committed, exclusive claim. Uncertain outcomes
are held, never retried automatically, including after a process restart.
"""
import hashlib
import json
import sqlite3
import threading
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .common import RuleError, clean_text, domain_key, normalize_url, valid_email, reserved_email
from .ranking import rank_lead


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


DEFAULTS = {"sender": "lead-desk-placeholder@gmail.com", "sender_name": "Laabh", "mode": "simulation",
            "portfolio": "https://thelaabhvarma.netlify.app", "daily_limit": 10,
            "discovery_provider": "nextgis"}


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with self.db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS leads (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, website TEXT NOT NULL,
                    domain TEXT, email TEXT DEFAULT '', category TEXT DEFAULT '',
                    city TEXT DEFAULT '', source_url TEXT DEFAULT '', contact_source TEXT DEFAULT '',
                    demo INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0, replied INTEGER DEFAULT 0,
                    audit_json TEXT DEFAULT '{}', score INTEGER DEFAULT 0, created TEXT, updated TEXT,
                    source_key TEXT UNIQUE, latitude REAL, longitude REAL, phone TEXT DEFAULT '',
                    phone_source TEXT DEFAULT '', website_status TEXT DEFAULT 'website', social_url TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS drafts (
                    id INTEGER PRIMARY KEY, lead_id INTEGER NOT NULL REFERENCES leads(id),
                    recipient TEXT, subject TEXT, body TEXT, revision INTEGER DEFAULT 1,
                    status TEXT DEFAULT 'draft', approval_hash TEXT DEFAULT '', mode TEXT DEFAULT '',
                    sender TEXT DEFAULT '', parent_id INTEGER REFERENCES drafts(id),
                    created TEXT, sent_at TEXT DEFAULT '', message_id TEXT DEFAULT '', error TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, created TEXT, kind TEXT, message TEXT);
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT, created TEXT);
                CREATE TABLE IF NOT EXISTS suppressed (email TEXT PRIMARY KEY, reason TEXT, created TEXT);
                CREATE TABLE IF NOT EXISTS searches (
                    id TEXT PRIMARY KEY,latitude REAL,longitude REAL,radius_km REAL,category TEXT,
                    limit_count INTEGER,city TEXT DEFAULT '',status TEXT DEFAULT 'queued',message TEXT DEFAULT '',
                    checked_count INTEGER DEFAULT 0,job_id TEXT DEFAULT '',created TEXT);
                CREATE TABLE IF NOT EXISTS search_leads (
                    search_id TEXT REFERENCES searches(id),lead_id INTEGER REFERENCES leads(id),distance_m REAL,
                    PRIMARY KEY(search_id,lead_id));
            """)
            self._migrate_leads(c)
            for key, val in DEFAULTS.items():
                c.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (key, json.dumps(val)))
            # A restart cannot tell whether a server accepted an in-flight email.
            c.execute("UPDATE drafts SET status='uncertain', error='App stopped during sending. Check Gmail Sent before taking further action.' WHERE status='sending'")
            c.execute("UPDATE searches SET status='interrupted',message='The app restarted. Search again to continue.' WHERE status IN ('queued','running')")

    def _migrate_leads(self,c):
        columns=[r['name'] for r in c.execute('PRAGMA table_info(leads)')]
        if 'source_key' in columns:return
        backup_dir=self.path.parent/'backups'
        backup_dir.mkdir(exist_ok=True)
        backup=sqlite3.connect(backup_dir/(self.path.stem+'-before-map.db'))
        try:c.backup(backup)
        finally:backup.close()
        c.execute('PRAGMA foreign_keys=OFF')
        try:
            c.execute('BEGIN IMMEDIATE')
            c.execute("""CREATE TABLE leads_map (
                id INTEGER PRIMARY KEY,name TEXT NOT NULL,website TEXT NOT NULL DEFAULT '',domain TEXT,
                email TEXT DEFAULT '',category TEXT DEFAULT '',city TEXT DEFAULT '',source_url TEXT DEFAULT '',contact_source TEXT DEFAULT '',
                demo INTEGER DEFAULT 0,blocked INTEGER DEFAULT 0,replied INTEGER DEFAULT 0,audit_json TEXT DEFAULT '{}',score INTEGER DEFAULT 0,
                created TEXT,updated TEXT,source_key TEXT UNIQUE,latitude REAL,longitude REAL,phone TEXT DEFAULT '',phone_source TEXT DEFAULT '',
                website_status TEXT DEFAULT 'website',social_url TEXT DEFAULT '')""")
            used=set()
            for row in c.execute('SELECT * FROM leads').fetchall():
                match=re.fullmatch(r'https://www\.openstreetmap\.org/(node|way|relation)/(\d+)',row['source_url'] or '')
                identity=match[1]+':'+match[2] if match else 'manual:'+uuid.uuid4().hex
                if identity in used:identity='manual:'+uuid.uuid4().hex
                used.add(identity)
                names=columns+['source_key']
                c.execute('INSERT INTO leads_map('+','.join(names)+') VALUES ('+','.join('?' for _ in names)+')',tuple(row[x] for x in columns)+(identity,))
            c.execute('DROP TABLE leads')
            c.execute('ALTER TABLE leads_map RENAME TO leads')
            if c.execute('PRAGMA foreign_key_check').fetchall():raise RuleError('The database migration could not preserve its relationships. A backup was retained.')
            c.commit()
        except Exception:
            c.rollback()
            raise
        finally:c.execute('PRAGMA foreign_keys=ON')

    @contextmanager
    def db(self):
        with self.lock:
            c = sqlite3.connect(self.path, timeout=15)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            try:
                yield c
                c.commit()
            except Exception:
                c.rollback()
                raise
            finally:
                c.close()

    def _event(self, c, kind, message):
        c.execute("INSERT INTO events(created,kind,message) VALUES (?,?,?)", (now(), kind, message))

    def settings(self):
        with self.db() as c:
            return {r['key']: json.loads(r['value']) for r in c.execute("SELECT * FROM settings")}

    def set_settings(self, values):
        with self.lock:
            return self._set_settings(values)

    def _set_settings(self, values):
        previous = self.settings()
        merged = {**previous, **{k: v for k, v in values.items() if k in DEFAULTS}}
        if merged['mode'] not in ('simulation', 'live'):
            raise RuleError("Choose simulation or live sending.")
        if merged['discovery_provider'] not in ('nextgis', 'public'):
            raise RuleError("Choose a supported discovery provider.")
        if not valid_email(merged['sender']) or not merged['sender'].lower().endswith('@gmail.com'):
            raise RuleError("Enter the Gmail address you will connect.")
        merged['sender'] = merged['sender'].strip().lower()
        merged['sender_name'] = clean_text(merged['sender_name'], 100)
        if not merged['sender_name'] or any(x in merged['sender_name'] for x in '\r\n'):
            raise RuleError("Enter a sender name on one line.")
        merged['portfolio'] = normalize_url(merged['portfolio'])
        try:
            merged['daily_limit'] = int(merged['daily_limit'])
        except (ValueError, TypeError):
            raise RuleError("Daily email limit must be 1 to 20.") from None
        if not 1 <= merged['daily_limit'] <= 20:
            raise RuleError("Daily email limit must be 1 to 20.")
        with self.db() as c:
            for k, v in merged.items():
                c.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(v), k))
            if any(merged[k] != previous[k] for k in ('sender', 'sender_name', 'mode', 'portfolio')):
                c.execute("UPDATE drafts SET status='draft', approval_hash='', revision=revision+1 WHERE status IN ('draft','approved')")
                self._event(c, 'settings', 'Sending settings changed. Pending approvals were cancelled.')
        return merged

    def add_lead(self,name,website='',category='',city='',email='',source_url='',demo=False,contact_source='',source_key='',latitude=None,longitude=None,phone='',phone_source='',website_status=None,social_url='',**unused):
        website=normalize_url(website) if website else ''
        domain=domain_key(website) if website else None
        name=clean_text(name,200) or domain
        if not name:raise RuleError('Enter a business name or website address.')
        email=clean_text(email,254).lower()
        if email and not valid_email(email):raise RuleError('Enter a single valid email address, or leave it blank.')
        is_osm=bool(re.fullmatch(r'(node|way|relation):\d+',source_key or ''))
        identity=source_key if is_osm else 'manual:'+uuid.uuid4().hex
        if latitude is not None or longitude is not None:
            from .research import resolve_area
            area=resolve_area(latitude=latitude,longitude=longitude)
            latitude,longitude=area['latitude'],area['longitude']
        status=website_status or ('website' if website else 'no_website_listed')
        if status not in ('website','no_website_listed','social_only'):raise RuleError('Invalid website listing status.')
        social_url=normalize_url(social_url) if social_url else ''
        with self.db() as c:
            existing=c.execute('SELECT * FROM leads WHERE source_key=?',(identity,)).fetchone() if is_osm else None
            if not existing and domain:
                if not is_osm:existing=c.execute('SELECT * FROM leads WHERE domain=? ORDER BY id LIMIT 1',(domain,)).fetchone()
                else:existing=c.execute("SELECT * FROM leads WHERE domain=? AND lower(name)=lower(?) AND source_key LIKE 'manual:%' ORDER BY id LIMIT 1",(domain,name)).fetchone()
            if existing:
                if is_osm:
                    # Refresh source-owned metadata; an explicitly edited contact stays authoritative.
                    sending=c.execute("SELECT 1 FROM drafts WHERE lead_id=? AND status='sending'",(existing['id'],)).fetchone()
                    changed_site=existing['website']!=website or existing['website_status']!=status
                    listed_contact=not existing['email'] or (existing['contact_source'] or '').startswith('https://www.openstreetmap.org/')
                    refreshed_email=(email or existing['email']) if listed_contact else existing['email']
                    if not sending:
                        c.execute('UPDATE leads SET name=?,website=?,domain=?,website_status=?,social_url=?,category=?,email=?,contact_source=?,audit_json=?,updated=? WHERE id=?',
                                  (name,website,domain,status,social_url,clean_text(category) or existing['category'],refreshed_email,
                                   clean_text(contact_source,2000) if email and listed_contact else existing['contact_source'],
                                   json.dumps({'status':'unchecked'}) if changed_site else existing['audit_json'],now(),existing['id']))
                        if changed_site or refreshed_email!=existing['email']:
                            c.execute("UPDATE drafts SET recipient=?,revision=revision+1,status='draft',approval_hash='' WHERE lead_id=? AND status IN ('draft','approved')",(refreshed_email,existing['id']))
                    c.execute('UPDATE leads SET source_key=?,latitude=coalesce(?,latitude),longitude=coalesce(?,longitude),source_url=?,phone=CASE WHEN phone=\'\' THEN ? ELSE phone END,phone_source=CASE WHEN phone_source=\'\' THEN ? ELSE phone_source END WHERE id=?',
                              (identity,latitude,longitude,clean_text(source_url,2000),clean_text(phone,100),clean_text(phone_source,2000),existing['id']))
                return self._lead(c.execute('SELECT * FROM leads WHERE id=?',(existing['id'],)).fetchone())
            values=(name,website,domain,email,clean_text(category),clean_text(city),clean_text(source_url,2000),clean_text(contact_source,2000),int(bool(demo)),now(),now(),identity,latitude,longitude,clean_text(phone,100),clean_text(phone_source,2000),status,social_url)
            cur=c.execute('''INSERT INTO leads(name,website,domain,email,category,city,source_url,contact_source,demo,created,updated,source_key,latitude,longitude,phone,phone_source,website_status,social_url)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',values)
            self._event(c,'lead',f'Added {name}'+(' (sample)' if demo else ''))
            return self._lead(c.execute('SELECT * FROM leads WHERE id=?',(cur.lastrowid,)).fetchone())

    def _lead(self,row):
        if not row:raise RuleError('This business was not found.')
        out=dict(row)
        out['audit']=json.loads(out.pop('audit_json'))
        opportunity=rank_lead(out)
        if not out['demo']:
            out['score']=opportunity['score']
            out['audit']['score_parts']=opportunity['parts']
        out['opportunity']=opportunity
        out['provisional']=opportunity['provisional']
        out['distance_m']=None
        return out

    def lead(self,lead_id):
        with self.db() as c:return self._lead(c.execute('SELECT * FROM leads WHERE id=?',(lead_id,)).fetchone())

    def leads(self):
        with self.db() as c:
            leads=[self._lead(r) for r in c.execute('SELECT * FROM leads')]
            latest=c.execute('SELECT id FROM searches ORDER BY rowid DESC LIMIT 1').fetchone()
            distances={r['lead_id']:r['distance_m'] for r in c.execute('SELECT lead_id,distance_m FROM search_leads WHERE search_id=?',(latest['id'],))} if latest else {}
            for lead in leads:lead['distance_m']=distances.get(lead['id'])
            return sorted(leads,key=lambda x:(x['blocked'],-x['score'],x['distance_m'] if x['distance_m'] is not None else float('inf'),x['source_key']))

    def create_search(self,area):
        identifier=uuid.uuid4().hex
        with self.db() as c:
            c.execute("UPDATE searches SET status='superseded',message='A newer location was selected.' WHERE status IN ('queued','running')")
            c.execute('INSERT INTO searches(id,latitude,longitude,radius_km,category,limit_count,city,created) VALUES (?,?,?,?,?,?,?,?)',
                      (identifier,area['latitude'],area['longitude'],area['radius_km'],area['category'],area['limit'],area.get('city',''),now()))
        return self.search(identifier)

    def attach_search_lead(self,search_id,lead_id,distance_m):
        with self.db() as c:c.execute('INSERT OR IGNORE INTO search_leads VALUES (?,?,?)',(search_id,lead_id,distance_m))

    def update_search(self,search_id,**values):
        allowed={'status','message','checked_count','job_id'}
        pairs=[(k,v) for k,v in values.items() if k in allowed]
        if not pairs:return
        with self.db() as c:
            c.execute('UPDATE searches SET '+','.join(k+'=?' for k,v in pairs)+" WHERE id=? AND status<>'superseded'",[v for k,v in pairs]+[search_id])

    def _search(self,c,row):
        if not row:return None
        out=dict(row);out['limit']=out.pop('limit_count')
        members=[]
        for r in c.execute('SELECT leads.*,search_leads.distance_m AS member_distance FROM leads JOIN search_leads ON leads.id=search_leads.lead_id WHERE search_id=?',(out['id'],)):
            lead=self._lead(r)
            members.append((-lead['score'],r['member_distance'] if r['member_distance'] is not None else float('inf'),lead['source_key'],lead['id']))
        out['lead_ids']=[x[3] for x in sorted(members)]
        return out

    def search(self,search_id):
        with self.db() as c:
            row=c.execute('SELECT * FROM searches WHERE id=?',(search_id,)).fetchone()
            if not row:raise RuleError('This search was not found.')
            return self._search(c,row)

    def latest_search(self):
        with self.db() as c:return self._search(c,c.execute('SELECT * FROM searches ORDER BY rowid DESC LIMIT 1').fetchone())

    def set_contact(self, lead_id, email):
        email = clean_text(email, 254).lower()
        if email and not valid_email(email):
            raise RuleError("Enter one valid business email address.")
        with self.db() as c:
            lead = self._lead(c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone())
            if c.execute("SELECT 1 FROM drafts WHERE lead_id=? AND status='sending'", (lead_id,)).fetchone():
                raise RuleError("An email is sending. Wait before changing this contact.")
            if lead['email'] != email:
                if lead['blocked'] or lead['replied']:
                    for address in (lead['email'], email):
                        if address:
                            c.execute("INSERT OR IGNORE INTO suppressed VALUES (?,?,?)", (address.lower(), 'Stopped conversation', now()))
                c.execute("UPDATE leads SET email=?,contact_source='Manually entered',updated=? WHERE id=?", (email, now(), lead_id))
                c.execute("UPDATE drafts SET recipient=?, revision=revision+1, status='draft', approval_hash='' WHERE lead_id=? AND status IN ('draft','approved')", (email, lead_id))
                self._event(c, 'contact', f"Updated contact for {lead['name']}; pending approvals cancelled.")
        return self.lead(lead_id)

    def save_audit(self, lead_id, audit, expected_website=None):
        with self.db() as c:
            lead = self._lead(c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone())
            if expected_website is not None and lead['website']!=expected_website:
                return lead
            email = lead['email']
            contact_source = lead['contact_source']
            contacts = audit.get('contacts', [])
            if not email and contacts:
                email = contacts[0]['email']
                contact_source = contacts[0]['source']
                c.execute("UPDATE drafts SET recipient=?,revision=revision+1,status='draft',approval_hash='' WHERE lead_id=? AND status IN ('draft','approved')", (email, lead_id))
            c.execute("UPDATE leads SET audit_json=?,score=?,email=?,contact_source=?,updated=? WHERE id=?", (json.dumps(audit), int(audit.get('score', 0)), email, contact_source, now(), lead_id))
            self._event(c, 'audit', f"Website checked for {lead['name']}: {audit.get('status', 'unknown')}")
        return self.lead(lead_id)

    def get_draft(self, draft_id):
        with self.db() as c:
            r = c.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
            if not r:
                raise RuleError("This message was not found.")
            return dict(r)

    def drafts(self):
        with self.db() as c:
            return [dict(r) for r in c.execute("SELECT drafts.*, leads.name AS business, leads.demo, leads.blocked, leads.replied FROM drafts JOIN leads ON leads.id=drafts.lead_id ORDER BY drafts.id DESC")]

    def _validate_message(self, recipient, subject, body, require_email=False):
        if recipient and not valid_email(recipient):
            raise RuleError("Enter one valid recipient email address.")
        if require_email and not valid_email(recipient):
            raise RuleError("Add a published or manually verified business email before approval.")
        if not subject.strip() or len(subject) > 200 or '\r' in subject or '\n' in subject:
            raise RuleError("Use a subject of 1–200 characters on one line.")
        if not body.strip() or len(body) > 12000:
            raise RuleError("Use a message of 1–12,000 characters.")
        if '\x00' in subject + body:
            raise RuleError("The message contains an unsupported character.")

    def draft(self, lead_id, subject, body, parent_id=None):
        with self.db() as c:
            lead = self._lead(c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone())
            if lead['blocked'] or lead['replied']:
                raise RuleError("Outreach is stopped for this business.")
            existing = c.execute("SELECT * FROM drafts WHERE lead_id=? AND status IN ('draft','approved') ORDER BY id DESC LIMIT 1", (lead_id,)).fetchone()
            if existing:
                return dict(existing)
            previous = c.execute("SELECT * FROM drafts WHERE lead_id=? AND status IN ('sent','sending','uncertain') ORDER BY id DESC LIMIT 1", (lead_id,)).fetchone()
            if parent_id:
                if not previous or previous['id'] != parent_id or previous['status'] != 'sent':
                    raise RuleError("A follow-up must refer to the most recent confirmed sent message.")
                if datetime.fromisoformat(previous['sent_at']) > datetime.now(timezone.utc) - timedelta(days=3):
                    raise RuleError("Wait at least three days before preparing a follow-up.")
            elif previous:
                raise RuleError("This business already has a sent or unresolved message. Use a follow-up after checking replies.")
            self._validate_message(lead['email'], subject, body)
            cur = c.execute("INSERT INTO drafts(lead_id,recipient,subject,body,parent_id,created) VALUES (?,?,?,?,?,?)", (lead_id, lead['email'], subject, body, parent_id, now()))
            self._event(c, 'draft', f"Prepared {'follow-up' if parent_id else 'email'} for {lead['name']}")
            return dict(c.execute("SELECT * FROM drafts WHERE id=?", (cur.lastrowid,)).fetchone())

    def edit_draft(self, draft_id, recipient, subject, body):
        recipient = clean_text(recipient, 254).lower()
        self._validate_message(recipient, subject, body)
        with self.db() as c:
            d = c.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
            if not d or d['status'] not in ('draft', 'approved'):
                raise RuleError("Only pending messages can be edited.")
            c.execute("UPDATE drafts SET recipient=?,subject=?,body=?,revision=revision+1,status='draft',approval_hash='',error='' WHERE id=?", (recipient, subject, body, draft_id))
            self._event(c, 'edit', f"Edited message #{draft_id}; approval cancelled.")
        return self.get_draft(draft_id)

    def _fingerprint(self, d, settings):
        content = [d[k] for k in ('id', 'revision', 'recipient', 'subject', 'body')]
        content += [settings[k] for k in ('sender', 'sender_name', 'mode', 'portfolio')]
        return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()

    def _can_contact(self, c, d, settings):
        lead = self._lead(c.execute("SELECT * FROM leads WHERE id=?", (d['lead_id'],)).fetchone())
        if lead['blocked'] or lead['replied']:
            raise RuleError("Outreach is stopped for this business.")
        self._validate_message(d['recipient'], d['subject'], d['body'], require_email=True)
        if c.execute("SELECT 1 FROM suppressed WHERE email=?", (d['recipient'].lower(),)).fetchone():
            raise RuleError("This email address is on your stopped-outreach list.")
        if settings['mode'] == 'live' and (lead['demo'] or reserved_email(d['recipient'])):
            raise RuleError("Sample and reserved email addresses cannot receive live outreach.")
        if settings['mode'] == 'live':
            duplicate = c.execute("SELECT * FROM drafts WHERE lower(recipient)=? AND id<>? AND status IN ('sent','sending','uncertain') ORDER BY id DESC LIMIT 1", (d['recipient'].lower(), d['id'])).fetchone()
            if duplicate and (not d['parent_id'] or duplicate['id'] != d['parent_id']):
                raise RuleError("This recipient has already been contacted or has an unresolved send.")
            # Suppression is recipient-wide, including when another business shares an address.
            if c.execute("SELECT 1 FROM leads WHERE lower(email)=? AND (blocked=1 OR replied=1)", (d['recipient'].lower(),)).fetchone():
                raise RuleError("This email address belongs to a stopped conversation.")
        return lead

    def approve(self, draft_id, revision):
        with self.db() as c:
            d = c.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
            if not d or d['status'] != 'draft' or d['revision'] != int(revision):
                raise RuleError("The message changed. Open the latest version and review it again.")
            settings = self.settings()
            self._can_contact(c, d, settings)
            c.execute("UPDATE drafts SET status='approved',approval_hash=?,mode=?,sender=? WHERE id=?", (self._fingerprint(d, settings), settings['mode'], settings['sender'], draft_id))
            self._event(c, 'approval', f"Approved message #{draft_id} to {d['recipient']} for {settings['mode']}.")
        return self.get_draft(draft_id)

    def revoke(self, draft_id):
        with self.db() as c:
            c.execute("UPDATE drafts SET status='draft',approval_hash='' WHERE id=? AND status='approved'", (draft_id,))
        return self.get_draft(draft_id)

    def deliver(self, draft_id, transport, expected=None):
        with self.db() as c:
            row = c.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone()
            if not row or row['status'] != 'approved':
                raise RuleError("Review and approve this exact message before sending.")
            d = dict(row)
            if expected and any(d.get(key) != value for key, value in expected.items()):
                raise RuleError("This queued message's approval changed. Review it again before sending.")
            settings = self.settings()
            if d['approval_hash'] != self._fingerprint(d, settings):
                raise RuleError("The approved content or sending settings changed. Review it again.")
            lead = self._can_contact(c, d, settings)
            if settings['mode'] == 'simulation':
                c.execute("UPDATE drafts SET status='simulated',sent_at=? WHERE id=?", (now(), draft_id))
                self._event(c, 'simulation', f"Simulated email to {lead['name']}. Nothing was sent.")
                return dict(c.execute("SELECT * FROM drafts WHERE id=?", (draft_id,)).fetchone())
            today = datetime.now(timezone.utc).date().isoformat()
            count = c.execute("SELECT count(*) FROM drafts WHERE status IN ('sent','sending','uncertain') AND mode='live' AND sent_at>=?", (today,)).fetchone()[0]
            if count >= settings['daily_limit']:
                raise RuleError("Your daily live-email limit has been reached. Remaining approvals are saved.")
            c.execute("UPDATE drafts SET status='sending',sent_at=? WHERE id=?", (now(), draft_id))
            self._event(c, 'sending', f"Sending approved message #{draft_id} to {lead['name']}.")
            payload = {**d, 'sender': settings['sender'], 'sender_name': settings['sender_name']}
            if d['parent_id']:
                parent = c.execute("SELECT message_id FROM drafts WHERE id=?", (d['parent_id'],)).fetchone()
                payload['in_reply_to'] = parent['message_id'] if parent else ''
        # No lock during the network request: the committed claim protects against repeats.
        try:
            message_id = transport(payload) or ''
            status, error = 'sent', ''
        except Exception:
            status, message_id = 'uncertain', ''
            error = 'Delivery could not be confirmed. Check Gmail Sent. This message will not be retried automatically.'
        with self.db() as c:
            c.execute("UPDATE drafts SET status=?,message_id=?,error=? WHERE id=?", (status, message_id, error, draft_id))
            self._event(c, status, f"Message #{draft_id} for {lead['name']}: {status}.")
        return self.get_draft(draft_id)

    def suppress(self, lead_id):
        with self.db() as c:
            lead = self._lead(c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone())
            self._suppress_addresses(c, lead, 'Stopped outreach')
            c.execute("UPDATE leads SET blocked=1 WHERE id=? OR (email<>'' AND lower(email)=?)", (lead_id, lead['email'].lower()))
            c.execute("UPDATE drafts SET status='cancelled',approval_hash='' WHERE status IN ('draft','approved') AND (lead_id=? OR (recipient<>'' AND lower(recipient)=?))", (lead_id, lead['email'].lower()))
            self._event(c, 'blocked', f"Stopped all outreach to {lead['name']}.")
        return self.lead(lead_id)

    def mark_reply(self, lead_id):
        with self.db() as c:
            lead = self._lead(c.execute("SELECT * FROM leads WHERE id=?", (lead_id,)).fetchone())
            self._suppress_addresses(c, lead, 'Reply recorded')
            c.execute("UPDATE leads SET replied=1 WHERE id=? OR (email<>'' AND lower(email)=?)", (lead_id, lead['email'].lower()))
            c.execute("UPDATE drafts SET status='cancelled',approval_hash='' WHERE status IN ('draft','approved') AND (lead_id=? OR (recipient<>'' AND lower(recipient)=?))", (lead_id, lead['email'].lower()))
            self._event(c, 'reply', f"Reply recorded for {lead['name']}; automated follow-ups stopped.")
        return self.lead(lead_id)

    def _suppress_addresses(self, c, lead, reason):
        addresses = {lead['email'].lower()} if lead['email'] else set()
        addresses.update(r[0].lower() for r in c.execute("SELECT DISTINCT recipient FROM drafts WHERE lead_id=? AND recipient<>''", (lead['id'],)))
        for address in addresses:
            c.execute("INSERT OR IGNORE INTO suppressed VALUES (?,?,?)", (address, reason, now()))
            c.execute("UPDATE drafts SET status='cancelled',approval_hash='' WHERE lower(recipient)=? AND status IN ('draft','approved')", (address,))

    def activity(self):
        with self.db() as c:
            return [dict(r) for r in c.execute("SELECT * FROM events ORDER BY id DESC LIMIT 200")]

    def cache_get(self, key, hours=24):
        with self.db() as c:
            row = c.execute("SELECT * FROM cache WHERE key=?", (key,)).fetchone()
            if row and datetime.fromisoformat(row['created']) > datetime.now(timezone.utc) - timedelta(hours=hours):
                return json.loads(row['value'])

    def cache_put(self, key, value):
        with self.db() as c:
            c.execute("INSERT OR REPLACE INTO cache VALUES (?,?,?)", (key, json.dumps(value), now()))
