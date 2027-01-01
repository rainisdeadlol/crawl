"""Classify TRACE misses by failure type, not only by category."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from verify.local_judge import score  # noqa: E402

SCRATCH = Path(os.environ.get('CRAWL_EVAL_SCRATCH', ''))
REPORTS = ROOT / 'reports'
RUNS = {
    'final17': SCRATCH / 'trace-v6-final17/results.jsonl',
    'final18': SCRATCH / 'trace-v6-final18/results.jsonl',
}
OFFICIAL = SCRATCH / 'trace-v6-official.ndjson'


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or '').lower()
    except ValueError:
        return ''


def error_class(row: dict) -> str:
    """Name the transport or gate error from stored run fields."""
    if str(row.get('rc')) == '-9':
        return 'harness_kill'
    blob = f"{row.get('failure_class') or ''} {row.get('error') or ''}"
    match = re.search(r'HTTP\s+(\d{3})', blob)
    if match:
        return f'http_{match.group(1)}'
    low = blob.lower()
    if 'transport error' in low or 'fetch failed' in low or 'is_request error' in low:
        return 'transport'
    if 'unusable content' in low:
        return 'unusable_content'
    if row.get('status') == 'ok' and not (row.get('text') or ''):
        return 'empty_success'
    if row.get('status') == 'ok':
        return 'content_judge'
    return 'unknown'


def miss_type(row: dict, verdict: str, error: str) -> str:
    """Name the failure surface the next fix must address."""
    if verdict == 'accessed':
        return 'not_a_miss'
    if error.startswith('http_'):
        return 'hard_http_wall'
    if error == 'harness_kill':
        return 'deadline_kill'
    if error == 'transport':
        return 'transport_failure'
    if error == 'unusable_content':
        return 'content_gate'
    if error == 'empty_success':
        return 'empty_success'
    if verdict == 'unclear':
        return 'judge_unclear'
    return 'judge_not_accessed'


def route_family(url: str, miss: str) -> str:
    """Name the owning route family. This is a triage label, not a fix claim."""
    h = host(url)
    if h in ('www.sec.gov', 'sec.gov'):
        return 'sec_exact_filing'
    if h in ('boards.greenhouse.io', 'job-boards.greenhouse.io') or gh_jid(url):
        return 'greenhouse_job_document'
    if h in ('stackoverflow.com', 'www.stackoverflow.com'):
        return 'stackoverflow_api'
    if h == 'www.nytimes.com':
        return 'nyt_public_reader'
    if h == 'www.courtlistener.com':
        return 'courtlistener_keyed_sideline'
    if miss.startswith('judge_'):
        return 'extraction_or_judge'
    return 'route_probe'


def gh_jid(url: str) -> bool:
    return 'gh_jid=' in url or bool(re.search(r'/jobs/\d+', url)) and host(url).startswith('careers.')


def classify(row: dict, truth: dict) -> dict:
    url = row.get('url') or ''
    text = row.get('text') or ''
    verdict = score(url, text)['verdict']
    official = bool(truth.get('success'))
    if official and verdict == 'accessed':
        outcome = 'both_accessed'
    elif official:
        outcome = 'competitive_miss'
    elif verdict == 'accessed':
        outcome = 'local_only'
    else:
        outcome = 'both_fail'
    error = error_class(row)
    miss = miss_type(row, verdict, error)
    return {
        'url': url,
        'host': host(url),
        'category': truth.get('category', 'unknown'),
        'outcome': outcome,
        'status': row.get('status'),
        'level': row.get('level'),
        'rc': row.get('rc'),
        'verdict': verdict,
        'text_len': row.get('text_len') or len(text),
        'error_class': error,
        'miss_type': miss,
        'route_family': route_family(url, miss),
    }


def markdown(rows: list[dict], name: str) -> str:
    miss = [r for r in rows if r['outcome'] == 'competitive_miss']
    lines = [
        f'# Failure taxonomy, {name}',
        '',
        'Re-derive with:',
        '',
        '```bash',
        f'.venv/bin/python verify/failure_taxonomy.py {name}',
        '```',
        '',
        f'Rows: {len(rows)}. Competitive misses: {len(miss)}.',
        '',
        '## Outcome',
        '',
        '| Outcome | Rows |',
        '|---|---:|',
    ]
    for key, count in Counter(r['outcome'] for r in rows).most_common():
        lines.append(f'| {key} | {count} |')
    for title, key in (
        ('Miss type', 'miss_type'),
        ('Error class', 'error_class'),
        ('Route family', 'route_family'),
        ('Engine level', 'level'),
    ):
        lines += ['', f'## {title}', '', '| Label | Misses |', '|---|---:|']
        for label, count in Counter(r[key] for r in miss).most_common():
            lines.append(f'| {label} | {count} |')
    lines += ['', '## Top hosts by miss type', '', '| Host | Misses | Main type |', '|---|---:|---|']
    for h, total in Counter(r['host'] for r in miss).most_common(15):
        types = Counter(r['miss_type'] for r in miss if r['host'] == h)
        lines.append(f'| {h} | {total} | {types.most_common(1)[0][0]} |')
    lines += ['', '## Rule', '', 'Every future sweep should emit this table beside the category table. A host count is not a diagnosis; the second axis must name the block, error, and judge surface.', '']
    return '\n'.join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('run', choices=sorted(RUNS))
    args = parser.parse_args()
    truth = {
        d['url']: d
        for d in load_jsonl(OFFICIAL)
        if d.get('provider') == 'context'
    }
    rows = [classify(r, truth.get(r.get('url'), {})) for r in load_jsonl(RUNS[args.run])]
    out = REPORTS / f'failure_taxonomy_{args.run}.md'
    out.write_text(markdown(rows, args.run))
    print(f'wrote {out}')
    print('outcomes', dict(Counter(r['outcome'] for r in rows)))
    print('miss_types', dict(Counter(r['miss_type'] for r in rows if r['outcome'] == 'competitive_miss')))


if __name__ == '__main__':
    main()
