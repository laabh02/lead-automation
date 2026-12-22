"""Bounded HTTP requests to public IPs, with DNS pinning and safe redirects."""
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit, urljoin

from .common import RuleError, normalize_url, domain_key

USER_AGENT = 'LaabhLeadDesk/1.0 (+https://thelaabhvarma.netlify.app; public website review)'


def public_target(url):
    url = normalize_url(url)
    p = urlsplit(url)
    host = p.hostname
    if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal', '.example', '.test', '.invalid')):
        raise RuleError('Only public websites can be checked.')
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal and not literal.is_global:
        raise RuleError('Private and local network addresses are not allowed.')
    try:
        addresses = socket.getaddrinfo(host, p.port or (443 if p.scheme == 'https' else 80), type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise RuleError('This website address could not be resolved.') from None
    if not addresses or any(not ipaddress.ip_address(x[4][0].split('%')[0]).is_global for x in addresses):
        raise RuleError('This address does not resolve exclusively to a public network.')
    return p, addresses[0]


def _request(url, method='GET', data=None, timeout=10, max_bytes=1_000_000):
    p, address = public_target(url)
    family, socktype, proto, _, target = address
    conn = http.client.HTTPConnection(p.hostname, p.port or (443 if p.scheme == 'https' else 80), timeout=timeout)
    sock = socket.socket(family, socktype, proto)
    sock.settimeout(timeout)
    try:
        sock.connect(target)
        if p.scheme == 'https':
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=p.hostname)
        conn.sock = sock
        headers = {'User-Agent': USER_AGENT, 'Accept': 'text/html, application/json, text/plain;q=0.8', 'Accept-Encoding': 'identity'}
        if data is not None:
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        path = p.path or '/'
        if p.query:
            path += '?' + p.query
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise RuleError('The response was too large to check safely.')
        return {'status': response.status, 'headers': {k.lower(): v for k, v in response.getheaders()}, 'body': body, 'url': url}
    finally:
        conn.close()
        sock.close()


def fetch_public(url, method='GET', data=None, timeout=10, max_bytes=1_000_000, restrict_domain=None, before_request=None, restrict_origin=None):
    # Keep service query strings while validating the full URL separately.
    raw = str(url)
    for _ in range(5):
        public_target(raw)
        if restrict_origin:
            current, expected = urlsplit(raw), urlsplit(restrict_origin)
            if (current.scheme, current.hostname, current.port or (443 if current.scheme == 'https' else 80)) != (expected.scheme, expected.hostname, expected.port or (443 if expected.scheme == 'https' else 80)):
                raise RuleError('The provider redirected outside its secure HTTPS origin. The request was stopped.')
        if restrict_domain and domain_key(raw) != restrict_domain:
            raise RuleError('This site redirects to a different business domain. Review that address manually.')
        if before_request and not before_request(raw):
            raise RuleError('This destination disallows the automated check in robots.txt.')
        result = _request(raw, method, data, timeout, max_bytes)
        if result['status'] in (301, 302, 303, 307, 308) and result['headers'].get('location'):
            raw = urljoin(raw, result['headers']['location'])
            if result['status'] in (301, 302, 303):
                method, data = 'GET', None
            continue
        return result
    raise RuleError('The website redirected too many times.')
