"""Optional Gmail adapters. Credentials stay encrypted on this Windows account."""
import ctypes
import email
import imaplib
import json
import os
import re
import smtplib
import ssl
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, formatdate, parseaddr, parsedate_to_datetime
from email import policy
from pathlib import Path

from .common import RuleError


class Blob(ctypes.Structure):
    _fields_ = [('cbData', ctypes.c_ulong), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(data, decrypt=False):
    if os.name != 'nt':
        raise RuleError('Saved Gmail connections require Windows. Discovery and simulations work without a connection.')
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt32 = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    if decrypt:
        ok = crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        ok = crypt32.CryptProtectData(ctypes.byref(source), 'Laabh Lead Desk Gmail', None, None, None, 1, ctypes.byref(target))
    if not ok:
        raise RuleError('Windows could not unlock the Gmail connection. Reconnect from Settings.')
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(target.pbData, ctypes.c_void_p))


def save_credentials(path, sender, app_password):
    password = re.sub(r'\s+', '', str(app_password))
    if not re.fullmatch(r'[A-Za-z]{16}', password):
        raise RuleError('Enter the 16-letter Google app password, not your normal Gmail password.')
    path = Path(path)
    encrypted = _crypt(json.dumps({'sender': sender, 'password': password}).encode())
    temp = path.with_suffix('.tmp')
    temp.write_bytes(encrypted)
    temp.replace(path)


def load_credentials(path, sender):
    try:
        data = json.loads(_crypt(Path(path).read_bytes(), decrypt=True))
    except (OSError, ValueError, RuleError):
        raise RuleError('Connect this Gmail account in Settings before live sending.') from None
    if data.get('sender') != sender:
        raise RuleError('The saved Gmail connection belongs to another sender. Reconnect in Settings.')
    return data['password']


def test_login(sender, password):
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=20, context=ssl.create_default_context()) as smtp:
            smtp.login(sender, password)
    except smtplib.SMTPAuthenticationError:
        raise RuleError('Google rejected the connection. Check the Gmail address, two-step verification and app password.') from None
    except OSError:
        raise RuleError('Gmail could not be reached. Check your internet connection and try again.') from None


def send_message(payload, password):
    msg = EmailMessage()
    msg['From'] = formataddr((payload['sender_name'], payload['sender']))
    msg['To'] = payload['recipient']
    msg['Subject'] = payload['subject']
    msg['Date'] = formatdate(localtime=False)
    msg['Message-ID'] = make_msgid(domain='gmail.com')
    if payload.get('in_reply_to'):
        msg['In-Reply-To'] = payload['in_reply_to']
        msg['References'] = payload['in_reply_to']
    msg.set_content(payload['body'])
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=25, context=ssl.create_default_context()) as smtp:
        smtp.login(payload['sender'], password)
        refused = smtp.send_message(msg, from_addr=payload['sender'], to_addrs=[payload['recipient']])
        if refused:
            raise RuleError('Gmail did not accept the recipient.')
    return str(msg['Message-ID'])


def reply_matches(sent, sender, references, received_at):
    if sender.lower() != sent['recipient'].lower() or not sent.get('message_id'):
        return False
    if sent['message_id'] not in references.split():
        return False
    try:
        return datetime.fromisoformat(received_at) >= datetime.fromisoformat(sent['sent_at'])
    except (ValueError, TypeError):
        return False


def sync_replies(store, password):
    sent = [d for d in store.drafts() if d['status'] == 'sent' and d.get('message_id') and not d['replied'] and not d['blocked']]
    if not sent:
        return 0
    sender = store.settings()['sender']
    earliest = min(datetime.fromisoformat(d['sent_at']) for d in sent)
    since = max(earliest, datetime.now(timezone.utc) - timedelta(days=60)).strftime('%d-%b-%Y')
    matched = set()
    try:
        with imaplib.IMAP4_SSL('imap.gmail.com', 993, ssl_context=ssl.create_default_context(), timeout=25) as inbox:
            inbox.login(sender, password)
            inbox.select('INBOX', readonly=True)
            status, data = inbox.search(None, 'SINCE', since)
            if status != 'OK':
                raise RuleError('Gmail could not search the inbox.')
            for uid in data[0].split()[-200:]:
                status, parts = inbox.fetch(uid, '(BODY.PEEK[HEADER.FIELDS (FROM DATE IN-REPLY-TO REFERENCES AUTO-SUBMITTED)])')
                if status != 'OK':
                    continue
                raw = next((p[1] for p in parts if isinstance(p, tuple)), b'')
                msg = email.message_from_bytes(raw, policy=policy.default)
                if str(msg.get('Auto-Submitted', 'no')).lower() != 'no':
                    continue
                address = parseaddr(str(msg.get('From', '')))[1].lower()
                references = str(msg.get('In-Reply-To', '')) + ' ' + str(msg.get('References', ''))
                try:
                    stamp = parsedate_to_datetime(str(msg.get('Date', '')))
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=timezone.utc)
                except (ValueError, TypeError):
                    continue
                for d in sent:
                    if d['lead_id'] not in matched and reply_matches(d, address, references, stamp.isoformat()):
                        store.mark_reply(d['lead_id'])
                        matched.add(d['lead_id'])
    except imaplib.IMAP4.error:
        raise RuleError('Google could not open the inbox. Reconnect Gmail or record replies manually.') from None
    return len(matched)
