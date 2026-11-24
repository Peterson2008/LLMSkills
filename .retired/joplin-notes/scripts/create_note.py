#!/usr/bin/env python3
"""Compatibility entrypoint: use the same guarded gateway, never import Markdown."""
import argparse
import json
import sys
from joplin_notes import JoplinError, dispatch


def main():
    p = argparse.ArgumentParser(description='通过统一入口新建 Joplin 笔记')
    p.add_argument('--title', required=True)
    p.add_argument('--notebook', default='Mac mini 部署')
    p.add_argument('--operation-id', required=True)
    p.add_argument('--dry-run', action='store_true')
    a = p.parse_args()
    try:
        data = dispatch({'command': 'list'})
        folders = [f for f in data['folders'] if f['title'] == a.notebook and not f['deleted_time']]
        if len(folders) != 1:
            raise JoplinError('目标笔记本不存在或同名；请使用统一入口并指定 --parent-id')
        result = dispatch({'command': 'create', 'title': a.title, 'parent_id': folders[0]['id'],
                           'operation_id': a.operation_id, 'dry_run': a.dry_run, 'body': sys.stdin.read()})
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (JoplinError, OSError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
