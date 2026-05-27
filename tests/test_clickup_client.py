"""Tests for app.backend.clickup_client (Story E0.S5).

Coverage:
- TokenBucket: consumes within limit, blocks when exceeded, drops old timestamps.
- ClickUpClient: raises when token missing, retries 5xx, waits on 429.
- get_client(): thread-safe singleton.

Stdlib-only fakes (no `requests`/`responses` libs).
"""

import io
import json
import os
import sys
import threading
import time
import urllib.error

import pytest

# Ensure `app/backend/` is importable as `clickup_client`.
REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
BACKEND_DIR = os.path.join(REPO_ROOT, 'app', 'backend')
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import clickup_client  # noqa: E402
from clickup_client import ClickUpClient, TokenBucket, get_client  # noqa: E402


# ---------------------------------------------------------------------------
# TokenBucket tests
# ---------------------------------------------------------------------------


def test_token_bucket_consumes_within_limit(monkeypatch):
    """5 consume() calls within a 5-token / 60s bucket must not sleep."""
    sleep_calls = []
    monkeypatch.setattr(clickup_client.time, 'sleep', lambda s: sleep_calls.append(s))

    bucket = TokenBucket(rate=5, per=60)
    for _ in range(5):
        bucket.consume()

    assert sleep_calls == [], (
        f"TokenBucket slept within limit; calls={sleep_calls}"
    )


def test_token_bucket_blocks_when_exceeded(monkeypatch):
    """3rd consume in a 2-token / 1s bucket must sleep (block)."""
    sleep_calls = []
    monkeypatch.setattr(clickup_client.time, 'sleep', lambda s: sleep_calls.append(s))

    # Stable clock — time.time() returns the same value, so timestamps never expire.
    fixed_now = 1_000_000.0
    monkeypatch.setattr(clickup_client.time, 'time', lambda: fixed_now)

    bucket = TokenBucket(rate=2, per=1)
    bucket.consume()  # token 1
    bucket.consume()  # token 2
    bucket.consume()  # blocked → sleep

    assert len(sleep_calls) == 1, (
        f"expected 1 sleep call after exceeding limit, got {sleep_calls}"
    )
    assert sleep_calls[0] > 0


def test_token_bucket_drops_old_timestamps(monkeypatch):
    """Once timestamps age past `per`, new consume() must not block."""
    sleep_calls = []
    monkeypatch.setattr(clickup_client.time, 'sleep', lambda s: sleep_calls.append(s))

    # Controllable clock.
    current = {'t': 1_000_000.0}
    monkeypatch.setattr(clickup_client.time, 'time', lambda: current['t'])

    bucket = TokenBucket(rate=2, per=1)
    bucket.consume()
    bucket.consume()

    # Advance clock past the window — old timestamps should be dropped.
    current['t'] += 2.0
    bucket.consume()

    assert sleep_calls == [], (
        f"TokenBucket slept despite expired timestamps; calls={sleep_calls}"
    )


# ---------------------------------------------------------------------------
# ClickUpClient tests
# ---------------------------------------------------------------------------


def test_client_raises_without_token(monkeypatch):
    """ClickUpClient() must raise RuntimeError when CLICKUP_API_TOKEN absent."""
    monkeypatch.delenv('CLICKUP_API_TOKEN', raising=False)
    with pytest.raises(RuntimeError, match='CLICKUP_API_TOKEN'):
        ClickUpClient()


class _FakeResponse:
    """Context-manager-compatible fake HTTP response (`urlopen` return)."""

    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._body


def _make_http_error(code, headers=None):
    return urllib.error.HTTPError(
        url='https://api.clickup.com/api/v2/team',
        code=code,
        msg='err',
        hdrs=headers or {},
        fp=io.BytesIO(b''),
    )


def test_get_retries_on_5xx(monkeypatch):
    """3 consecutive 500s: sleep called 2× (attempts 0,1); exception re-raised on 3rd."""
    monkeypatch.setenv('CLICKUP_API_TOKEN', 'tok')
    monkeypatch.setenv('CLICKUP_TEAM_ID', 'team')

    sleep_calls = []
    monkeypatch.setattr(clickup_client.time, 'sleep', lambda s: sleep_calls.append(s))

    call_count = {'n': 0}

    def fake_urlopen(req, timeout=None):
        call_count['n'] += 1
        raise _make_http_error(500)

    monkeypatch.setattr(
        clickup_client.urllib.request, 'urlopen', fake_urlopen
    )

    client = ClickUpClient()
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        client._get('/team/123')

    assert excinfo.value.code == 500
    assert call_count['n'] == 3, f"expected 3 attempts, got {call_count['n']}"
    assert len(sleep_calls) == 2, (
        f"expected 2 sleep calls (between attempts), got {sleep_calls}"
    )
    # Exponential: 2^0=1, 2^1=2
    assert sleep_calls == [1, 2]


def test_get_waits_on_429(monkeypatch):
    """429 with X-RateLimit-Reset=2 → sleep(<=120), then success on retry."""
    monkeypatch.setenv('CLICKUP_API_TOKEN', 'tok')
    monkeypatch.setenv('CLICKUP_TEAM_ID', 'team')

    sleep_calls = []
    monkeypatch.setattr(clickup_client.time, 'sleep', lambda s: sleep_calls.append(s))

    state = {'n': 0}

    def fake_urlopen(req, timeout=None):
        state['n'] += 1
        if state['n'] == 1:
            raise _make_http_error(429, headers={'X-RateLimit-Reset': '2'})
        return _FakeResponse({'team': {'id': 'team'}})

    monkeypatch.setattr(
        clickup_client.urllib.request, 'urlopen', fake_urlopen
    )

    client = ClickUpClient()
    result = client._get('/team/team')

    assert result == {'team': {'id': 'team'}}
    assert state['n'] == 2
    assert len(sleep_calls) == 1
    assert sleep_calls[0] <= 120, (
        f"sleep on 429 must be capped at 120s, got {sleep_calls[0]}"
    )


def test_singleton_returns_same_instance_multi_thread(monkeypatch):
    """10 threads calling get_client() concurrently must all receive the same object."""
    monkeypatch.setenv('CLICKUP_API_TOKEN', 'tok')
    monkeypatch.setenv('CLICKUP_TEAM_ID', 'team')

    # Reset singleton state for a clean test.
    clickup_client._client_instance = None

    barrier = threading.Barrier(10)
    results = []
    results_lock = threading.Lock()

    def worker():
        barrier.wait()  # release all 10 simultaneously
        inst = get_client()
        with results_lock:
            results.append(inst)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(results) == 10
    first = results[0]
    for inst in results[1:]:
        assert inst is first, "get_client() returned different instances across threads"

    # Cleanup so other tests start from a known state.
    clickup_client._client_instance = None
