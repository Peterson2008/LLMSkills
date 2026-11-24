#!/usr/bin/env python3
"""Work-log formatting only; all Joplin I/O uses the shared Mac mini gateway."""
from __future__ import annotations
import argparse
import datetime
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'joplin-notes' / 'scripts'))
from joplin_notes import JoplinError, dispatch

def parse_items(raw: str) -> list[tuple[str, str]]:
    raw = raw.strip("\n")
    if not raw.strip():
        raise JoplinError("没有日志内容；请从 stdin 传入 Markdown")

    headings = list(re.finditer(r"(?m)^###\s+(.*)$", raw))
    if not headings:
        lines = raw.splitlines()
        return [(lines[0].strip(), "\n".join(lines[1:]).strip())]

    items: list[tuple[str, str]] = []
    for index, match in enumerate(headings):
        title = re.sub(r"^\d+[.、\\]*\s*", "", match.group(1).strip())
        start = match.end()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(raw)
        items.append((title, raw[start:end].strip()))
    return items


def format_item(number: int, title: str, body: str) -> str:
    block = f"### {number}. {title}"
    if body:
        block += f"\n\n{body}"
    return block


def build_new_body(
    body: str,
    items: list[tuple[str, str]],
    date: str,
) -> str:
    h1 = re.search(r"(?m)^#[ \t]+工作日志[ \t]*$", body)
    if not h1:
        body = f"# 工作日志\n\n{body.strip()}"
        h1 = re.search(r"(?m)^#[ \t]+工作日志[ \t]*$", body)
    assert h1 is not None

    day_headings = list(
        re.finditer(r"(?m)^##[ \t]+(\d{4}-\d{2}-\d{2})(?:[ \t].*)?$", body)
    )
    day_index = next((i for i, heading in enumerate(day_headings) if heading.group(1) == date), None)
    first_day = day_headings[day_index] if day_index is not None else None

    if first_day:
        next_day = day_headings[day_index + 1] if day_index + 1 < len(day_headings) else None
        block_end = next_day.start() if next_day else len(body)
        current_day = body[first_day.end() : block_end]
        used_numbers = [
            int(number)
            for number in re.findall(r"(?m)^###[ \t]+(\d+)[.、]", current_day)
        ]
        start_number = max(used_numbers, default=0) + 1
        addition = "\n\n".join(
            format_item(start_number + index, title, item_body)
            for index, (title, item_body) in enumerate(items)
        )
        head = body[:block_end].rstrip()
        tail = body[block_end:].lstrip()
        return f"{head}\n\n{addition}" + (f"\n\n{tail}" if tail else "\n")

    addition = "\n\n".join(
        format_item(index + 1, title, item_body)
        for index, (title, item_body) in enumerate(items)
    )
    new_day = f"## {date}\n\n{addition}"
    insert_at = next((h.start() for h in day_headings if h.group(1) < date), len(body)) if day_headings else h1.end()
    head = body[:insert_at].rstrip()
    tail = body[insert_at:].lstrip()
    return f"{head}\n\n{new_day}" + (f"\n\n{tail}" if tail else "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description='通过统一 Joplin 工具更新已有工作日志')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('check', 'update'):
        p = sub.add_parser(name)
        p.add_argument('--note-id')
        p.add_argument('--title', choices=['工作日志'], default='工作日志')
        if name == 'update':
            p.add_argument('--date')
            p.add_argument('--operation-id', required=True)
            p.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        if args.command == 'check':
            result = dispatch({'command': 'check', 'title': '工作日志', 'note_id': args.note_id})
        else:
            date = args.date or datetime.date.today().isoformat()
            if datetime.date.fromisoformat(date).isoformat() != date:
                raise JoplinError('日期格式必须为 YYYY-MM-DD')
            items = parse_items(sys.stdin.read())
            # Work-log requests must be retried as the same prepared update, not rebuilt after a partial success.
            # The common gateway rejects operation-id reuse with a changed payload.
            note = dispatch({'command': 'read', 'title': '工作日志', 'note_id': args.note_id})
            body = build_new_body(note['body'], items, date)
            result = dispatch({'command': 'update', 'title': '工作日志', 'note_id': note['id'],
                               'revision': note['revision'], 'body': body,
                               'operation_id': args.operation_id, 'dry_run': args.dry_run})
            result.update(date=date, item_count=len(items))
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (JoplinError, OSError, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
