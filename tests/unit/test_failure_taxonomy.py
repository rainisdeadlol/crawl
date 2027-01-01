"""Tests for the failure taxonomy classifier."""
from verify.failure_taxonomy import classify, error_class, miss_type


def test_http_wall_classification():
    row = {
        'url': 'https://www.nytimes.com/a',
        'status': 'error',
        'level': 'blocked',
        'rc': 1,
        'failure_class': 'HTTP 403 for https://www.nytimes.com/a',
        'error': 'HTTP 403 for https://www.nytimes.com/a',
        'text': '',
    }
    err = error_class(row)
    assert err == 'http_403'
    assert miss_type(row, 'not_accessed', err) == 'hard_http_wall'


def test_deadline_kill_classification():
    row = {
        'url': 'https://www.sec.gov/Archives/edgar/data/1/000000000000000000/a.htm',
        'status': 'error',
        'level': 'blocked',
        'rc': -9,
        'failure_class': None,
        'error': None,
        'text': '',
    }
    assert error_class(row) == 'harness_kill'
    assert miss_type(row, 'not_accessed', 'harness_kill') == 'deadline_kill'


def test_text_rejection_classification():
    row = {
        'url': 'https://example.test/a',
        'status': 'ok',
        'level': 'complete',
        'rc': 0,
        'failure_class': None,
        'error': None,
        'text': 'A' * 500,
        'text_len': 500,
    }
    assert error_class(row) == 'content_judge'
    assert miss_type(row, 'unclear', 'content_judge') == 'judge_unclear'


def test_greenhouse_family_route():
    row = {
        'url': 'https://careers.example.test/jobs/123?gh_jid=123',
        'status': 'error',
        'level': 'blocked',
        'rc': 1,
        'failure_class': 'HTTP 404 for https://careers.example.test/jobs/123',
        'error': None,
        'text': '',
    }
    out = classify(row, {'success': True, 'category': 'jobs'})
    assert out['outcome'] == 'competitive_miss'
    assert out['route_family'] == 'greenhouse_job_document'
