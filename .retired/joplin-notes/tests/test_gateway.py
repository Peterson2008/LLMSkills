import copy
import base64
import importlib.util
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import Mock
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from joplin_notes import Backend, JoplinError, fingerprint, perform


class Fake(Backend):
    def __init__(self):
        self.profile = Path('/unused')
        self.notes = [dict(id='n1', title='工作日志', body='# 工作日志\n\n旧正文', parent_id='f1',
                           updated_time=1, deleted_time=0, is_conflict=0, encryption_applied=0,
                           markup_language=1, is_todo=0)]
        self.folders = [dict(id='f1', title='笔记本', parent_id='', deleted_time=0)]
        self.edits = 0
        self.creates = 0
        self.syncs = 0
        self.fail_sync_at = None
        self.noop = False

    def validate(self): pass
    def check_credentials(self): pass
    def prepare_editor(self): pass
    def rows(self, table): return copy.deepcopy(self.notes if table == 'notes' else self.folders)
    def sync(self):
        self.syncs += 1
        if self.syncs == self.fail_sync_at:
            raise JoplinError('模拟同步失败')
    def edit(self, note, body):
        self.edits += 1
        if not self.noop:
            actual = next(n for n in self.notes if n['id'] == note['id'])
            actual['body'] = body
            actual['updated_time'] += 1
    def create_empty(self, title, folder_id):
        self.creates += 1
        note = {**self.notes[0], 'id': 'n2', 'title': title, 'body': '', 'parent_id': folder_id}
        self.notes.append(note)
        return copy.deepcopy(note)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.b = Fake()
        self.req = dict(command='update', title='工作日志', note_id='n1',
                        revision=fingerprint(self.b.notes[0]), body='新正文', operation_id='test-update-001')
    def tearDown(self): self.tmp.cleanup()
    def run_request(self, req=None): return perform(req or self.req, self.b, self.state)

    def test_updates_only_body_and_verifies(self):
        r = self.run_request()
        self.assertTrue(r['server_synced'])
        self.assertFalse(r['macbook_verified'])
        self.assertEqual(self.b.notes[0]['title'], '工作日志')
        self.assertEqual(self.b.notes[0]['parent_id'], 'f1')
        self.assertEqual(self.b.notes[0]['body'], '新正文')
    def test_wrong_title_with_id_rejected(self):
        self.req['title'] = '其他笔记'
        with self.assertRaises(JoplinError): self.run_request()
        self.assertEqual(self.b.edits, 0)
    def test_deleted_note_rejected(self):
        self.b.notes[0]['deleted_time'] = 123
        with self.assertRaises(JoplinError): self.run_request()
        self.assertEqual(self.b.edits, 0)
    def test_deleted_parent_rejected(self):
        self.b.folders[0]['deleted_time'] = 123
        with self.assertRaises(JoplinError): self.run_request()
    def test_conflict_rejected(self):
        self.b.notes[0]['is_conflict'] = 1
        with self.assertRaises(JoplinError): self.run_request()
    def test_stale_revision_rejected(self):
        self.b.notes[0]['body'] = '另一设备修改'
        with self.assertRaises(JoplinError): self.run_request()
        self.assertEqual(self.b.edits, 0)
    def test_sync_failure_prevents_write(self):
        self.b.fail_sync_at = 1
        with self.assertRaises(JoplinError): self.run_request()
        self.assertEqual(self.b.edits, 0)
    def test_noop_editor_not_reported_success(self):
        self.b.noop = True
        with self.assertRaises(JoplinError): self.run_request()
    def test_retry_after_upload_failure_does_not_append_twice(self):
        self.req['command'] = 'append'
        self.b.fail_sync_at = 2
        with self.assertRaises(JoplinError): self.run_request()
        expected = self.b.notes[0]['body']
        r = self.run_request()
        self.assertTrue(r['server_synced'])
        self.assertEqual(self.b.edits, 1)
        self.assertEqual(self.b.notes[0]['body'], expected)
    def test_resume_finishes_pending_upload_without_rewriting(self):
        self.req['command'] = 'append'
        self.b.fail_sync_at = 2
        with self.assertRaises(JoplinError): self.run_request()
        r = self.run_request(dict(command='resume', operation_id=self.req['operation_id']))
        self.assertTrue(r['server_synced'])
        self.assertEqual(self.b.edits, 1)
    def test_complete_retry_does_not_write_again(self):
        self.run_request()
        self.assertTrue(self.run_request()['replayed'])
        self.assertEqual(self.b.edits, 1)
    def test_changed_request_same_operation_rejected(self):
        self.run_request()
        self.req['body'] = '另一条'
        with self.assertRaises(JoplinError): self.run_request()
    def test_create_retry_does_not_duplicate(self):
        req = dict(command='create', title='新笔记', parent_id='f1', body='正文', operation_id='create-note-001')
        self.b.fail_sync_at = 2
        with self.assertRaises(JoplinError): self.run_request(req)
        self.run_request(req)
        self.assertEqual(self.b.creates, 1)
    def test_create_deleted_same_title_rejected(self):
        self.b.notes[0]['deleted_time'] = 123
        req = dict(command='create', title='工作日志', parent_id='f1', body='正文', operation_id='create-note-001')
        with self.assertRaises(JoplinError): self.run_request(req)
        self.assertEqual(self.b.creates, 0)
    def test_dry_run_never_writes(self):
        self.req['dry_run'] = True
        self.assertTrue(self.run_request()['dry_run'])
        self.assertEqual(self.b.edits, 0)
    def test_ambiguous_title_rejected(self):
        self.b.notes.append({**self.b.notes[0], 'id': 'n2'})
        with self.assertRaises(JoplinError):
            self.run_request(dict(command='read', title='工作日志'))
    def test_operation_record_is_private(self):
        self.run_request()
        p = next((self.state/'operations').glob('*.json'))
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_image_update_embeds_resource_and_retry_does_not_attach_again(self):
        calls = []
        def attach(note, data):
            calls.append(data)
            return note, '![](:/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa)'
        self.b.attach_png = attach
        self.req.update(body='正文\n{{JOPLIN_IMAGE}}', image_base64=base64.b64encode(b'\x89PNG\r\n\x1a\nTEST').decode())
        self.b.fail_sync_at = 2
        with self.assertRaises(JoplinError): self.run_request()
        self.run_request()
        self.assertEqual(len(calls), 1)
        self.assertIn('![](:/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa)', self.b.notes[0]['body'])
        self.assertNotIn('{{JOPLIN_IMAGE}}', self.b.notes[0]['body'])

    def test_image_without_placeholder_stops_before_write(self):
        self.req['image_base64'] = base64.b64encode(b'\x89PNG\r\n\x1a\nTEST').decode()
        with self.assertRaises(JoplinError): self.run_request()
        self.assertEqual(self.b.edits, 0)


class AuthTests(unittest.TestCase):
    def test_missing_password_stops_before_sync_or_edit(self):
        b = Fake()
        b.check_credentials = lambda: Backend.check_credentials(b)
        b.cli = Mock(return_value=SimpleNamespace(stdout='sync.9.password = \n'))
        with self.assertRaisesRegex(JoplinError, 'AUTH_MISSING'):
            perform({'command': 'update'}, b, Path('/unused'))
        self.assertEqual((b.syncs, b.edits), (0, 0))

    def test_probe_does_not_claim_authentication(self):
        result = perform({'command': 'probe'}, Fake(), Path('/unused'))
        self.assertTrue(result['credentials_available'])
        self.assertFalse(result['authentication_verified'])

    def test_masked_password_is_available(self):
        b = Backend()
        b.cli = Mock(return_value=SimpleNamespace(stdout='sync.9.password = ********\n'))
        b.check_credentials()

    def test_403_with_finished_marker_still_fails(self):
        with tempfile.TemporaryDirectory() as d:
            b = Backend(Path(d))
            def sync(*args):
                (Path(d)/'log.txt').write_text('Synchronizer: [error] Forbidden (403)\nSync: finished:\n')
                return SimpleNamespace(stdout='Completed', stderr='')
            b.cli = sync
            with self.assertRaisesRegex(JoplinError, 'AUTH_REJECTED'):
                b.sync()

    def test_login_uses_stdin_and_syncs_without_editing(self):
        b = Fake()
        b.cli = Mock(return_value=SimpleNamespace(stdout=''))
        request = {'command': 'login', 'password': 'test-only-secret'}
        result = perform(request, b, Path('/unused'))
        self.assertNotIn('password', request)
        self.assertTrue(result['server_synced'])
        self.assertEqual((b.syncs, b.edits), (1, 0))
        self.assertEqual(b.cli.call_args.args, ('config', '--import'))
        self.assertNotIn('test-only-secret', str(result))

    def test_decrypt_warning_does_not_hide_success_or_allow_encrypted_target(self):
        with tempfile.TemporaryDirectory() as d:
            b = Fake()
            b.profile = Path(d)
            def sync(*args):
                with (Path(d)/'log.txt').open('a') as f: f.write('Sync: finished:\n')
                return SimpleNamespace(stdout='Completed\n/!\\ Your password is needed to decrypt some of your data. Type `:e2ee decrypt` to set it.', stderr='')
            b.cli = sync
            b.sync = lambda: Backend.sync(b)
            r = perform({'command': 'sync'}, b, Path(d))
            self.assertTrue(r['server_synced'])
            self.assertTrue(r['warnings'])
            with self.assertRaisesRegex(JoplinError, 'ENCRYPTION_LOCKED'):
                perform({'command': 'update'}, b, Path(d))
            self.assertEqual(b.edits, 0)
            b.notes[0]['encryption_applied'] = 1
            with self.assertRaises(JoplinError):
                perform({'command': 'read', 'title': '工作日志'}, b, Path(d))

    def test_other_warning_or_sync_error_still_fails(self):
        with tempfile.TemporaryDirectory() as d:
            b = Backend(Path(d))
            for output in ['Completed\n/!\\ Unknown warning', 'Completed\nLast error: failed']:
                def sync(*args):
                    with (Path(d)/'log.txt').open('a') as f: f.write('Sync: finished:\n')
                    return SimpleNamespace(stdout=output, stderr='')
                b.cli = sync
                with self.assertRaises(JoplinError): b.sync()


class JournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p = Path(__file__).resolve().parents[2] / 'work-journal/scripts/prepend_worklog.py'
        spec = importlib.util.spec_from_file_location('journal', p)
        cls.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)
    def test_same_day_numbering(self):
        old = '# 工作日志\n\n## 2026-11-16\n\n### 3. 先前\n\n- 内容\n\n## 2026-11-15\n\n旧记录'
        new = self.m.build_new_body(old, [('新增', '- 新内容')], '2026-11-16')
        self.assertIn('### 4. 新增', new)
        self.assertTrue(new.endswith('## 2026-11-15\n\n旧记录'))
    def test_existing_older_day_not_duplicated(self):
        old = '# 工作日志\n\n## 2026-11-16\n\n新\n\n## 2026-11-15\n\n### 1. 旧'
        new = self.m.build_new_body(old, [('补充', '- 内容')], '2026-11-15')
        self.assertEqual(new.count('## 2026-11-15'), 1)
        self.assertIn('### 2. 补充', new)
    def test_missing_older_day_inserted_in_order(self):
        old = '# 工作日志\n\n## 2026-11-16\n\n新\n\n## 2026-11-14\n\n旧'
        new = self.m.build_new_body(old, [('补充', '- 内容')], '2026-11-15')
        self.assertLess(new.index('2026-11-16'), new.index('2026-11-15'))
        self.assertLess(new.index('2026-11-15'), new.index('2026-11-14'))

if __name__ == '__main__': unittest.main()
