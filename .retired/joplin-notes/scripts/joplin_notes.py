#!/usr/bin/env python3
"""One guarded Joplin CLI client on Mac mini; other machines use SSH/JSON stdin."""
from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
import tempfile
import time

JOPLIN = '/opt/homebrew/bin/joplin'
REMOTE_SCRIPT = '/Users/jw/PycharmProjects/LLMSkills/joplin-notes/scripts/joplin_notes.py'
PROFILE = Path.home() / '.config/joplin'
STATE = Path.home() / '.local/share/joplin-agent'


class JoplinError(RuntimeError):
    pass


def fingerprint(note: dict) -> str:
    # Includes deletion, title, folder, and revision: never treat a stale body as current.
    return hashlib.sha256(json.dumps(note, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def is_macmini() -> bool:
    p = subprocess.run(['/usr/sbin/scutil', '--get', 'ComputerName'], capture_output=True, text=True)
    return p.returncode == 0 and p.stdout.strip().lower() == 'macmini'


@contextlib.contextmanager
def operation_lock(state: Path):
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(state, 0o700)
    with (state / 'writer.lock').open('a') as lock:
        deadline = time.monotonic() + 30
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise JoplinError('另一项 Joplin 操作仍在运行；稍后重试，不要绕过锁')
                time.sleep(0.2)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


class Backend:
    def __init__(self, profile: Path = PROFILE):
        self.profile = profile

    def cli(self, *args: str, env_extra: dict | None = None, input_text: str | None = None):
        env = {**os.environ, 'PATH': '/opt/homebrew/bin:/usr/bin:/bin:' + os.environ.get('PATH', '')}
        env.update(env_extra or {})
        try:
            p = subprocess.run([JOPLIN, '--profile', str(self.profile), *args], env=env,
                               **({'stdin': subprocess.DEVNULL} if input_text is None else {'input': input_text}),
                               capture_output=True, text=True, timeout=600)
        except subprocess.TimeoutExpired as exc:
            raise JoplinError('Joplin 操作超时；状态可能已改变，请先查阅，不要重复创建') from exc
        if p.returncode:
            raise JoplinError(f'Joplin {args[0]} 失败（退出码 {p.returncode}）；请检查本机日志')
        return p

    def settings(self) -> dict:
        return json.loads((self.profile / 'settings.json').read_text())

    def validate(self):
        s = self.settings()
        if s.get('sync.target') != 9 or s.get('sync.9.path', '').rstrip('/') != 'https://joplin.enqi.work':
            raise JoplinError('Mac mini CLI 同步目标与预期不符')
        if not (self.profile / 'database.sqlite').is_file():
            raise JoplinError('CLI 本地数据库不存在')

    def sync(self):
        log = self.profile / 'log.txt'
        offset = log.stat().st_size if log.exists() else 0
        p = self.cli('sync')
        with log.open('rb') as stream:
            if log.stat().st_size >= offset:
                stream.seek(offset)
            recent = stream.read().decode('utf-8', errors='replace')
        output = p.stdout + '\n' + p.stderr
        if 'Master key is not loaded' in output + '\n' + recent:
            raise JoplinError('ENCRYPTION_LOCKED：CLI 未加载端到端加密主密钥，无法上传修改；'
                              '这不是 Server 登录密码错误。请在 mini 的交互终端执行 joplin e2ee decrypt，完成后 resume 原操作')
        if re.search(r'Too many login attempts|\(429\)', output + '\n' + recent, re.I):
            raise JoplinError('AUTH_RATE_LIMITED：登录尝试触发服务端限流；停止重试，按服务端提示等待后再核对凭据')
        if re.search(r'Forbidden|\(403\)|Unauthorized|\(401\)', output + '\n' + recent, re.I):
            raise JoplinError('AUTH_REJECTED：同步返回 401/403；检查当前账号、密码和服务端权限。'
                              '如需重新保存密码，运行本工具 login；/api/ping 正常不代表认证成功')
        # Sync can succeed while a different/old encryption key remains locked.
        # Only exempt this exact known warning; note() still rejects encrypted targets.
        decrypt_warning = '/!\\ Your password is needed to decrypt some of your data. Type `:e2ee decrypt` to set it.'
        if decrypt_warning in output:
            self.sync_warnings = ['部分数据尚需解密密码；服务器同步与本地解密是两个状态，未解密目标不能编辑']
            output = output.replace(decrypt_warning, '')
        failed = re.search(r'Last error:\s*\S|ENOTFOUND|ECONNREFUSED|ETIMEDOUT|/!\\', output, re.I)
        if failed or '[error]' in recent or 'Sync: finished:' not in recent:
            raise JoplinError('未确认本次同步完整成功；停止后续写入，请检查 CLI 日志')

    def check_credentials(self):
        # CLI masks secure settings itself. Never export all settings or print this output.
        output = self.cli('config', 'sync.9.password').stdout
        if not re.search(r'sync\.9\.password\s*=\s*\*{8}(?:\s|$)', output):
            raise JoplinError('AUTH_MISSING：Mac mini CLI 未加载同步密码；请在自己的终端运行 '
                              'python3 ' + REMOTE_SCRIPT + ' login。密码只在终端隐藏输入，不要发到聊天中')

    def save_password(self, password: str):
        if not isinstance(password, str) or not password:
            raise JoplinError('密码不能为空')
        self.cli('config', '--import', input_text=json.dumps({'sync.9.password': password}))

    def rows(self, table: str) -> list[dict]:
        if table not in ('notes', 'folders'):
            raise JoplinError('不支持的数据类型')
        # Read-only snapshots only. All mutations go through the Joplin CLI.
        with sqlite3.connect((self.profile / 'database.sqlite').as_uri() + '?mode=ro', uri=True) as db:
            db.execute('PRAGMA query_only=ON')
            db.row_factory = sqlite3.Row
            columns = ('id,title,body,parent_id,updated_time,deleted_time,is_conflict,'
                       'encryption_applied,markup_language,is_todo' if table == 'notes'
                       else 'id,title,parent_id,deleted_time')
            return [dict(r) for r in db.execute(f'SELECT {columns} FROM {table}')]

    def folder(self, folder_id: str):
        folders = {f['id']: f for f in self.rows('folders')}
        seen = set()
        current = folder_id
        while current:
            if current in seen or current not in folders:
                raise JoplinError('目标笔记本不存在或层级异常')
            f = folders[current]
            if f.get('deleted_time'):
                raise JoplinError('目标笔记本已删除；不会恢复或写入')
            seen.add(current)
            current = f.get('parent_id')
        return folders[folder_id]

    def note(self, note_id: str | None, title: str | None = None) -> dict:
        matches = [n for n in self.rows('notes') if n['id'] == note_id] if note_id else [
            n for n in self.rows('notes') if n['title'] == title]
        if not matches:
            raise JoplinError('找不到目标笔记；不会自动创建')
        if len(matches) != 1:
            raise JoplinError('存在同名笔记；请用 --note-id 指定')
        n = matches[0]
        if title is not None and n['title'] != title:
            raise JoplinError('笔记 ID 对应的标题不匹配')
        if n.get('deleted_time'):
            raise JoplinError('目标笔记在回收站；不会恢复、修改或重新创建')
        if n.get('is_conflict') or n.get('encryption_applied') or n.get('markup_language') != 1:
            raise JoplinError('目标是冲突、未解密或非 Markdown 笔记；停止自动编辑')
        self.folder(n['parent_id'])
        return n

    def prepare_editor(self):
        if self.settings().get('editor'):
            raise JoplinError('CLI 已配置自定义编辑器，会覆盖安全编辑器；停止，不改动此设置')

    def edit(self, note: dict, body: str):
        self.prepare_editor()
        self.cli('use', note['parent_id'])
        with tempfile.TemporaryDirectory(prefix='joplin-agent-') as directory:
            root = Path(directory)
            payload = root / 'note.md'
            # CLI edit requires TITLE + blank line + BODY, not a Markdown heading.
            payload.write_text(note['title'] + '\n\n' + body, encoding='utf-8')
            payload.chmod(0o600)
            editor = root / 'editor.py'
            editor.write_text('import pathlib, sys\n' +
                              f'pathlib.Path(sys.argv[1]).write_bytes(pathlib.Path({str(payload)!r}).read_bytes())\n')
            editor.chmod(0o600)
            self.cli('edit', note['id'], env_extra={'EDITOR': shlex.join([sys.executable, str(editor)])})

    def create_empty(self, title: str, folder_id: str) -> dict:
        self.cli('use', folder_id)
        self.cli('mknote', title)
        matches = [n for n in self.rows('notes') if n['title'] == title and n['parent_id'] == folder_id]
        if len(matches) != 1:
            raise JoplinError('新建结果不唯一；停止，不再次创建')
        return self.note(matches[0]['id'], title)

    def attach_png(self, note: dict, data: bytes) -> tuple[dict, str]:
        self.cli('use', note['parent_id'])
        with tempfile.TemporaryDirectory(prefix='joplin-image-') as directory:
            path = Path(directory) / 'joplin-flow.png'
            path.write_bytes(data)
            path.chmod(0o600)
            self.cli('attach', note['id'], str(path))
        actual = self.note(note['id'], note['title'])
        links = re.findall(r'!\[[^\]]*\]\(:/[a-f0-9]{32}\)', actual['body'])
        added = [link for link in links if link not in note['body']]
        if len(added) != 1 or actual['body'].replace(added[0], '').strip() != note['body'].strip():
            raise JoplinError('附件写入结果不确定；保留记录，不能重复添加')
        if any(actual[k] != note[k] for k in ('parent_id', 'is_todo', 'markup_language')):
            raise JoplinError('附件写入后笔记属性变化；停止')
        return actual, added[0]


def save_record(path: Path, data: dict):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.operation-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def verify_written(backend: Backend, expected: dict, body: str) -> dict:
    actual = backend.note(expected['id'], expected['title'])
    if any(actual[k] != expected[k] for k in ('parent_id', 'is_todo', 'markup_language')) or actual['body'] != body:
        raise JoplinError('写后回读不一致；未确认成功，请人工核对，不自动覆盖或恢复')
    return actual


def public_note(note: dict, body: bool = False) -> dict:
    result = {k: note[k] for k in ('id', 'title', 'parent_id', 'updated_time')}
    result['revision'] = fingerprint(note)
    if body:
        result['body'] = note['body']
    return result


def perform(request: dict, backend: Backend, state: Path) -> dict:
    result = _perform(request, backend, state)
    if getattr(backend, 'sync_warnings', None):
        result['warnings'] = backend.sync_warnings
    return result


def _perform(request: dict, backend: Backend, state: Path) -> dict:
    action = request['command']
    backend.validate()
    if action == 'login':
        backend.save_password(request.pop('password', ''))
        backend.check_credentials()
        backend.sync()
        return {'ok': True, 'credentials_available': True, 'server_synced': True,
                'macbook_verified': False}
    backend.check_credentials()
    if action == 'probe':
        backend.prepare_editor()
        return {'ok': True, 'host': 'macmini', 'profile': str(backend.profile),
                'sync_target': 'https://joplin.enqi.work', 'notes_changed': False,
                'credentials_available': True, 'authentication_verified': False}
    backend.sync()
    if action == 'sync':
        return {'ok': True, 'server_synced': True, 'macbook_verified': False}
    if action == 'resume':
        op_id = request.get('operation_id', '')
        if not re.fullmatch(r'[a-zA-Z0-9_-]{8,80}', op_id):
            raise JoplinError('无效操作编号')
        path = state / 'operations' / (op_id + '.json')
        if not path.exists():
            raise JoplinError('找不到操作记录')
        record = json.loads(path.read_text())
        if record['stage'] == 'complete':
            return {**record['result'], 'replayed': True}
        if record['stage'] != 'written':
            raise JoplinError('写入结果未确认；需先核对记录和笔记，不能自动重做')
        note = verify_written(backend, record['note'], record['body'])
        result = {**public_note(note), 'server_synced': True, 'macbook_verified': False, 'operation_id': op_id}
        record.update(stage='complete', result=result)
        save_record(path, record)
        return result
    if action == 'list':
        return {'notes': [{k: n[k] for k in ('id', 'title', 'parent_id', 'deleted_time', 'is_conflict')}
                          for n in backend.rows('notes') if not request.get('title') or n['title'] == request['title']],
                'folders': backend.rows('folders')}
    if action in ('check', 'read'):
        return public_note(backend.note(request.get('note_id'), request.get('title')), action == 'read')
    if action not in ('create', 'update', 'append'):
        raise JoplinError('不支持的操作；恢复、删除、移动和重命名未开放')
    if getattr(backend, 'sync_warnings', None):
        raise JoplinError('ENCRYPTION_LOCKED：同步完成但仍有加密密钥未解锁；先完成 e2ee decrypt 再写入，避免本地已改却无法加密上传')
    body = request.get('body', '')
    if not isinstance(body, str) or not body.strip():
        raise JoplinError('正文不能为空')
    image_data = None
    if request.get('image_base64'):
        if action != 'update' or body.count('{{JOPLIN_IMAGE}}') != 1:
            raise JoplinError('图片只支持 update，正文须含一个 {{JOPLIN_IMAGE}} 占位符')
        image_data = base64.b64decode(request['image_base64'], validate=True)
        if not image_data.startswith(b'\x89PNG\r\n\x1a\n') or len(image_data) > 8 * 1024 * 1024:
            raise JoplinError('仅支持不超过 8 MiB 的 PNG 图片')
    op_id = request.get('operation_id', '')
    if not re.fullmatch(r'[a-zA-Z0-9_-]{8,80}', op_id):
        raise JoplinError('写入需要唯一 --operation-id（8–80 位字母、数字、下划线或短横线）；重试沿用原值')
    operations = state / 'operations'
    operations.mkdir(parents=True, exist_ok=True, mode=0o700)
    record_path = operations / (op_id + '.json')
    digest = hashlib.sha256(json.dumps({k: v for k, v in request.items() if k != 'dry_run'},
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if record_path.exists():
        record = json.loads(record_path.read_text())
        if record['request_hash'] != digest:
            raise JoplinError('operation-id 已用于不同请求，拒绝重用')
        if record['stage'] == 'complete':
            return {**record['result'], 'replayed': True}
        if record['stage'] == 'written':
            note = verify_written(backend, record['note'], record['body'])
            # The sync at the start has retried the pending upload; never reapply the append/create.
            result = {**public_note(note), 'server_synced': True, 'macbook_verified': False, 'operation_id': op_id}
            record.update(stage='complete', result=result)
            save_record(record_path, record)
            return result
        raise JoplinError(f'上次写入结果未确认；先检查操作记录 {record_path}，不要换 operation-id 重建')
    if action == 'create':
        title = request.get('title', '')
        if not title.strip() or '\n' in title or '\r' in title or title.startswith('-'):
            raise JoplinError('新笔记标题不能为空、多行或以短横线开头')
        folder_id = request.get('parent_id')
        backend.folder(folder_id)
        if any(n['title'] == title for n in backend.rows('notes')):
            raise JoplinError('已有同名笔记（可能在回收站）；停止新建，请先核对')
        before = None
    else:
        if not request.get('note_id') or not request.get('title') or not request.get('revision'):
            raise JoplinError('修改需要 --note-id、--title 和 read 返回的 --revision')
        before = backend.note(request['note_id'], request['title'])
        if fingerprint(before) != request['revision']:
            raise JoplinError('笔记已变化；请重新读取并合并，未写入')
        if action == 'append':
            body = before['body'].rstrip() + ('\n\n' if before['body'].strip() else '') + body
    if request.get('dry_run'):
        return {'dry_run': True, 'body': body, 'title': request.get('title'), 'notes_changed': False}
    backend.prepare_editor()
    record = {'request_hash': digest, 'stage': 'prepared', 'before': before, 'body': body}
    save_record(record_path, record)
    try:
        if before is None:
            note = backend.create_empty(request['title'], request['parent_id'])
            record['note'] = note
            record['stage'] = 'created'
            save_record(record_path, record)
        else:
            note = backend.note(before['id'], before['title'])
            if fingerprint(note) != fingerprint(before):
                raise JoplinError('写入前检测到并发修改，停止')
        if image_data is not None:
            record['stage'] = 'attachment_pending'
            save_record(record_path, record)
            note, image_link = backend.attach_png(note, image_data)
            body = body.replace('{{JOPLIN_IMAGE}}', image_link)
            record.update(stage='attached', note=note, body=body)
            save_record(record_path, record)
        backend.edit(note, body)
        actual = verify_written(backend, note, body)
        record.update(stage='written', note=actual)
        save_record(record_path, record)
        backend.sync()
        actual = verify_written(backend, actual, body)
        result = {**public_note(actual), 'server_synced': True, 'macbook_verified': False, 'operation_id': op_id}
        record.update(stage='complete', result=result)
        save_record(record_path, record)
        return result
    except (JoplinError, OSError) as exc:
        raise JoplinError(f'{exc}；操作阶段={record["stage"]}，草稿和记录保留于 {record_path}') from exc


def dispatch(request: dict) -> dict:
    if is_macmini():
        with operation_lock(STATE):
            return perform(request, Backend(), STATE)
    # Fixed command, no titles, private note bodies or tokens in shell arguments.
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'macmini',
                        'python3 ' + shlex.quote(REMOTE_SCRIPT) + ' --worker'],
                       input=json.dumps(request, ensure_ascii=False), capture_output=True, text=True)
    try:
        result = json.loads(p.stdout)
    except json.JSONDecodeError as exc:
        raise JoplinError('无法取得 Mac mini 的有效响应；不要切换到另一客户端重复写入') from exc
    if p.returncode or 'error' in result:
        raise JoplinError(result.get('error', 'Mac mini 操作失败'))
    return result


def build_parser():
    parser = argparse.ArgumentParser(description='通过 Mac mini 的唯一客户端读写 Joplin')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('probe', help='检查配置和密码可读性，不同步、不验证服务端认证')
    sub.add_parser('login', help='终端隐藏输入当前账号密码，保存到 Mac mini CLI 并验证同步')
    sub.add_parser('sync')
    resume = sub.add_parser('resume', help='核对并同步已写入的原操作，不重新写入')
    resume.add_argument('--operation-id', required=True)
    listing = sub.add_parser('list', help='列出笔记元数据，包含回收站状态')
    listing.add_argument('--title')
    for command in ('check', 'read', 'update', 'append', 'create'):
        p = sub.add_parser(command)
        p.add_argument('--title', required=True)
        if command != 'create':
            p.add_argument('--note-id', required=command in ('update', 'append'))
        if command in ('update', 'append', 'create'):
            p.add_argument('--operation-id', required=True)
            p.add_argument('--dry-run', action='store_true')
            if command == 'create':
                p.add_argument('--parent-id', required=True)
            else:
                p.add_argument('--revision', required=True)
            if command == 'update':
                p.add_argument('--image-file', help='嵌入一张 PNG，正文用 {{JOPLIN_IMAGE}} 指定位置')
    return parser


def main():
    try:
        if sys.argv[1:] == ['--worker']:
            if not is_macmini():
                raise JoplinError('worker 只能在 Mac mini 运行')
            request = json.load(sys.stdin)
            with operation_lock(STATE):
                result = perform(request, Backend(), STATE)
        else:
            request = vars(build_parser().parse_args())
            if request['command'] == 'login':
                if not sys.stdin.isatty():
                    raise JoplinError('login 必须由用户在终端执行，不能从聊天或文件传入密码')
                request['password'] = getpass.getpass('当前 Joplin Server 账号密码（隐藏输入）：')
            if request['command'] in ('create', 'update', 'append'):
                request['body'] = sys.stdin.read()
            image_file = request.pop('image_file', None)
            if image_file:
                request['image_base64'] = base64.b64encode(Path(image_file).read_bytes()).decode('ascii')
            result = dispatch(request)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (JoplinError, OSError, ValueError, sqlite3.Error) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
