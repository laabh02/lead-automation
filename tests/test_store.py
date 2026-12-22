import tempfile
import unittest
import threading
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from leaddesk.store import Store, RuleError

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "work")
        self.s = Store(Path(self.tmp.name) / 'test.db')
        self.lead = self.s.add_lead('Studio', 'https://studio-business.com', email='hello@studio-business.com')
    def tearDown(self):
        self.tmp.cleanup()
    def draft(self, lead=None):
        return self.s.draft((lead or self.lead)['id'], 'A website idea', 'Hello, one website idea for your business.')
    def approved(self, lead=None):
        d = self.draft(lead)
        return self.s.approve(d['id'], d['revision'])
    def test_duplicate_domain_keeps_one_business(self):
        second = self.s.add_lead('Duplicate', 'https://www.studio-business.com/contact')
        self.assertEqual(second['id'], self.lead['id'])
        self.assertEqual(len(self.s.leads()), 1)

    def test_concurrent_preferences_save_cannot_undo_discovery_connection(self):
        self.s.set_settings({'discovery_provider':'public'})
        original=self.s.settings
        captured=threading.Event()
        connection_done=threading.Event()
        errors=[]
        def settings():
            values=original()
            if threading.current_thread().name=='pref-save' and not captured.is_set():
                captured.set()
                connection_done.wait(.5)
            return values
        self.s.settings=settings
        def preferences():
            try:self.s.set_settings({'daily_limit':11})
            except Exception as exc:errors.append(exc)
        def connect():
            captured.wait(1)
            try:self.s.set_settings({'discovery_provider':'nextgis'})
            except Exception as exc:errors.append(exc)
            finally:connection_done.set()
        first=threading.Thread(target=preferences,name='pref-save')
        second=threading.Thread(target=connect)
        first.start();second.start();first.join(2);second.join(2)
        self.assertFalse(first.is_alive() or second.is_alive())
        self.assertEqual(errors,[])
        self.assertEqual(original()['discovery_provider'],'nextgis')
        self.assertEqual(original()['daily_limit'],11)
    def test_edit_revokes_approval_and_stale_version_fails(self):
        d = self.approved()
        updated = self.s.edit_draft(d['id'], 'new@studio-business.com', 'Different subject', 'Changed body')
        self.assertEqual(updated['status'], 'draft')
        with self.assertRaises(RuleError): self.s.approve(d['id'], d['revision'])
        with self.assertRaises(RuleError): self.s.deliver(d['id'], lambda *a: self.fail('Must not send'))
    def test_unapproved_message_cannot_send(self):
        d = self.draft()
        with self.assertRaises(RuleError): self.s.deliver(d['id'], lambda *a: self.fail('Must not send'))
    def test_simulation_never_calls_transport(self):
        d = self.approved()
        result = self.s.deliver(d['id'], lambda *a: self.fail('Simulation called real sender'))
        self.assertEqual(result['status'], 'simulated')
    def test_mode_switch_cancels_approval(self):
        d = self.approved()
        self.s.set_settings({'mode': 'live'})
        self.assertEqual(self.s.get_draft(d['id'])['status'], 'draft')
    def test_stale_draft_review_after_mode_change_cannot_approve(self):
        d = self.draft()
        self.s.set_settings({'mode': 'live'})
        with self.assertRaises(RuleError): self.s.approve(d['id'], d['revision'])
    def test_queued_simulation_cannot_use_a_later_live_approval(self):
        d = self.approved()
        expected = {'revision': d['revision'], 'approval_hash': d['approval_hash'], 'mode': d['mode']}
        self.s.set_settings({'mode': 'live'})
        changed = self.s.get_draft(d['id'])
        self.s.approve(changed['id'], changed['revision'])
        with self.assertRaises(RuleError): self.s.deliver(d['id'], lambda *a: self.fail('Stale simulation sent live'), expected=expected)
    def test_blocked_edited_recipient_stays_suppressed(self):
        d = self.draft()
        self.s.edit_draft(d['id'], 'another@business-mail.com', d['subject'], d['body'])
        self.s.suppress(self.lead['id'])
        other = self.s.add_lead('Another business', 'https://other-business.com', email='another@business-mail.com')
        with self.assertRaises(RuleError): self.approved(other)
    def test_old_email_remains_suppressed_after_contact_changes(self):
        self.s.suppress(self.lead['id'])
        self.s.set_contact(self.lead['id'], 'changed@business-mail.com')
        other = self.s.add_lead('Another business', 'https://other-business.com', email='hello@studio-business.com')
        with self.assertRaises(RuleError): self.approved(other)
    def test_daily_limit_applies_across_different_recipients(self):
        self.s.set_settings({'mode':'live', 'daily_limit':1})
        first = self.approved()
        self.s.deliver(first['id'], lambda message: None)
        second = self.s.add_lead('Second', 'https://second-business.com', email='hello@second-business.com')
        d = self.approved(second)
        with self.assertRaises(RuleError): self.s.deliver(d['id'],lambda *a: self.fail('Daily limit ignored'))
    def test_live_demo_is_blocked(self):
        demo = self.s.add_lead('Demo', 'https://demo.example', email='hi@demo.example', demo=True)
        self.s.set_settings({'mode': 'live'})
        with self.assertRaises(RuleError): self.approved(demo)
    def test_real_delivery_is_claimed_once(self):
        self.s.set_settings({'mode': 'live'})
        d = self.approved()
        sent = []
        def deliver():
            try: return self.s.deliver(d['id'], lambda message: sent.append(message))['status']
            except RuleError: return 'blocked'
        with ThreadPoolExecutor(2) as pool: outcomes = list(pool.map(lambda _: deliver(), range(2)))
        self.assertEqual(len(sent), 1)
        self.assertCountEqual(outcomes, ['sent', 'blocked'])
    def test_ambiguous_failure_is_held_without_retry(self):
        self.s.set_settings({'mode': 'live'})
        d = self.approved()
        def broken(message): raise TimeoutError('unknown delivery')
        self.assertEqual(self.s.deliver(d['id'], broken)['status'], 'uncertain')
        with self.assertRaises(RuleError): self.s.deliver(d['id'], broken)
        with self.assertRaises(RuleError): self.draft()
    def test_blocking_lead_cancels_pending_approval(self):
        d = self.approved()
        self.s.suppress(self.lead['id'])
        with self.assertRaises(RuleError): self.s.deliver(d['id'], lambda *a: self.fail('Must not send'))
    def test_reply_stops_followup(self):
        self.s.set_settings({'mode': 'live'})
        d = self.approved()
        self.s.deliver(d['id'], lambda message: None)
        self.s.mark_reply(self.lead['id'])
        with self.assertRaises(RuleError): self.s.draft(self.lead['id'], 'Following up', 'Hello', parent_id=d['id'])
    def test_email_header_injection_rejected(self):
        d = self.draft()
        with self.assertRaises(RuleError): self.s.edit_draft(d['id'], 'hi@studio-business.com', 'Subject\r\nBcc: other@test.com', 'body')
    def test_duplicate_recipient_across_businesses_is_blocked(self):
        self.s.set_settings({'mode': 'live'})
        a = self.approved()
        self.s.deliver(a['id'], lambda message: None)
        other = self.s.add_lead('Second', 'https://another-business.com', email='hello@studio-business.com')
        with self.assertRaises(RuleError): self.approved(other)

if __name__ == '__main__': unittest.main()
