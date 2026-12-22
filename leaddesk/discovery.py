"""Provider connection and failure handling, separate from website crawling."""
import json
import re
import ssl
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

from .common import RuleError
from .mail import _crypt
from .network import fetch_public

PUBLIC_ENDPOINT = 'https://overpass.private.coffee/api/interpreter'
PROVIDER_LOCK = threading.RLock()
TEST_QUERY = '[out:json][timeout:5];node(1);out;'


class Discovery:
    def __init__(self, store=None, secret_path=None, fetch=fetch_public):
        self.store = store
        self.secret_path = Path(secret_path) if secret_path else None
        self.fetch = fetch

    def provider(self):
        return self.store.settings().get('discovery_provider', 'public') if self.store else 'public'

    def _key(self):
        try:
            record = json.loads(_crypt(self.secret_path.read_bytes(), decrypt=True))
            if record.get('provider') == 'nextgis' and self._valid_key(record.get('key', '')):
                return record['key']
        except (OSError, ValueError, RuleError, AttributeError):
            pass
        raise RuleError('Connect your free NextGIS discovery key in Settings → Lead discovery.')

    @staticmethod
    def _valid_key(key):
        return bool(re.fullmatch(r'[A-Za-z0-9._~-]{8,512}', key))

    def _parse_key(self, text):
        key = str(text or '').strip()
        if '://' in key:
            p = urlsplit(key)
            if p.scheme != 'https' or p.hostname != 'overpass.nextgis.com' or p.port not in (None, 443) or p.username or p.password or p.query or p.fragment:
                raise RuleError('Use the API key or the https://overpass.nextgis.com/…/api/interpreter link from your NextGIS account.')
            match = re.fullmatch(r'/([A-Za-z0-9._~-]{8,512})/api/interpreter/?', p.path)
            if not match:
                raise RuleError('Paste the complete Overpass link from NextGIS, or just its API key.')
            key = match[1]
        if not self._valid_key(key):
            raise RuleError('Enter the NextGIS Overpass API key, not your account password.')
        return key

    def _record(self, **values):
        if self.store:
            old = self.store.cache_get('discovery-health', hours=24 * 365) or {}
            self.store.cache_put('discovery-health', {**old, **values, 'checked_at': datetime.now(timezone.utc).isoformat(timespec='seconds')})

    def _cooldown(self, provider):
        record = self.store.cache_get('discovery-cooldown:' + provider, hours=24 * 365) if self.store else None
        return max(0, int((record or {}).get('until', 0) - time.time() + 0.999))

    def _pause(self, provider, seconds):
        if self.store:
            self.store.cache_put('discovery-cooldown:' + provider, {'until': time.time() + seconds})

    def status(self):
        provider = self.provider()
        connected = False
        if provider == 'nextgis':
            try:
                self._key()
                connected = True
            except RuleError:
                pass
        health = self.store.cache_get('discovery-health', hours=24 * 365) if self.store else None
        return {'provider': provider, 'connected': connected, 'name': 'NextGIS' if provider == 'nextgis' else 'Public community server',
                'cooldown_seconds': self._cooldown(provider), 'health': health or {}}

    def _request(self, query, provider, key=None):
        from urllib.parse import urlencode
        remaining = self._cooldown(provider)
        if remaining:
            raise RuleError(f'The discovery provider asked us to wait. Try again in {remaining} seconds.')
        endpoint = f'https://overpass.nextgis.com/{key}/api/interpreter' if provider == 'nextgis' else PUBLIC_ENDPOINT
        domain = 'overpass.nextgis.com' if provider == 'nextgis' else 'overpass.private.coffee'
        try:
            response = self.fetch(endpoint, method='POST', data=urlencode({'data': query}).encode(), timeout=25, max_bytes=8_000_000, restrict_domain=domain, restrict_origin='https://' + domain)
        except ssl.SSLCertVerificationError:
            message = 'The discovery server certificate could not be verified. The connection was stopped; certificate verification remains enabled.'
            self._record(status='certificate_error', message=message, provider=provider)
            raise RuleError(message) from None
        except (OSError, TimeoutError):
            self._pause(provider, 60)
            message = ('NextGIS did not respond within the connection time limit. Try again after one minute.' if provider == 'nextgis' else
                       'The public discovery server is not responding. Connect a free NextGIS key in Settings → Lead discovery, or use Add a website / Import CSV.')
            self._record(status='timeout', message=message, provider=provider)
            raise RuleError(message) from None
        except RuleError:
            message = 'The discovery connection could not be resolved or redirected outside its secure address. Check the provider connection and try again.'
            self._record(status='connection_error', message=message, provider=provider)
            raise RuleError(message) from None
        status = response['status']
        if status == 429:
            retry = response.get('headers', {}).get('retry-after', '60')
            try:
                delay = int(retry)
            except (TypeError, ValueError):
                try:
                    stamp = parsedate_to_datetime(retry)
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                    delay = int(stamp.timestamp() - time.time())
                except (TypeError, ValueError):
                    delay = 60
            delay = min(max(delay, 30), 86400)
            self._pause(provider, delay)
            message = f'The discovery provider is limiting requests. Please wait {delay} seconds before searching again.'
        elif status in (401, 403):
            message = 'NextGIS rejected this API key. Create or renew the Overpass key in your free account, then reconnect it in Settings.' if provider == 'nextgis' else 'The public discovery server rejected access. Connect a free NextGIS key in Settings.'
        elif status == 406:
            message = 'The discovery server rejected this application request (HTTP 406). This is an access restriction, not a timeout. Connect your free NextGIS key in Settings.'
        elif status == 400:
            message = 'The discovery provider could not run this map query (HTTP 400). No automatic retry was attempted.'
        elif status >= 500:
            self._pause(provider, 60)
            message = f'The discovery provider is unavailable (HTTP {status}). Try again after one minute.'
        elif status != 200:
            message = f'The discovery provider returned HTTP {status}. Check the provider connection in Settings.'
        else:
            try:
                payload = json.loads(response['body'])
                if not isinstance(payload, dict) or not isinstance(payload.get('elements'), list):
                    raise ValueError()
            except (ValueError, TypeError, UnicodeError):
                message = 'The provider returned a page instead of valid map data. Check that you created an Overpass API key and reconnect it in Settings.'
            else:
                if payload.get('remark'):
                    self._pause(provider, 30)
                    reason = str(payload['remark']).lower()
                    if 'memory' in reason:
                        message = 'The map query exceeded its memory allowance. Try a single category, or update the app query settings.'
                    elif 'timed out' in reason or 'timeout' in reason:
                        message = 'The map query exceeded the provider time limit. Wait 30 seconds, then try one business category.'
                    else:
                        message = 'The map query was incomplete or exceeded the provider limit. Wait 30 seconds, then try one business category.'
                else:
                    self._record(status='ok', message='Discovery connection verified.', provider=provider)
                    return payload
        self._record(status='http_' + str(status), message=message, provider=provider)
        raise RuleError(message)

    def request(self, query):
        with PROVIDER_LOCK:
            provider = self.provider()
            return self._request(query, provider, self._key() if provider == 'nextgis' else None)

    def connect(self, text):
        if not self.store or not self.secret_path:
            raise RuleError('Open the local app to save a discovery connection.')
        key = self._parse_key(text) if str(text or '').strip() else self._key()
        with PROVIDER_LOCK:
            self._request(TEST_QUERY, 'nextgis', key)
            encrypted = _crypt(json.dumps({'provider': 'nextgis', 'key': key}).encode())
            temporary = self.secret_path.with_suffix('.tmp')
            temporary.write_bytes(encrypted)
            temporary.replace(self.secret_path)
            self.store.set_settings({'discovery_provider': 'nextgis'})
        return self.status()

    def disconnect(self):
        with PROVIDER_LOCK:
            if self.secret_path:
                self.secret_path.unlink(missing_ok=True)
            self.store.set_settings({'discovery_provider': 'public'})
        return self.status()
