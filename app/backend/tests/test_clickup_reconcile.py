"""Tests for clickup_reconcile (E3) — watermark catch-up + stuck recovery.

Covers:
- reconcile_all advances watermark to max(date_updated) and applies each task
- incremental passes date_updated_gt=watermark; full=True passes None
- per-list error is recorded, other lists still processed
- find_stuck_bootstraps: outcome='stuck' + stale 'running' detected, fresh/probe excluded
- consume_stuck calls resume_fn for each stuck job
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from clickup_reconcile import (  # noqa: E402
    reconcile_all, find_stuck_bootstraps, consume_stuck,
)


class MockSupa:
    def __init__(self, lists=None, watermarks=None, bootstrap_rows=None):
        self.calls = []
        self._lists = lists if lists is not None else [{'clickup_list_id': 'L1'}]
        self._watermarks = watermarks or {}
        self._bootstrap_rows = bootstrap_rows or []
        self.state_writes = []

    def __call__(self, method, path, body=None, **kwargs):
        self.calls.append({'method': method, 'path': path, 'body': body})
        if method == 'GET' and path.startswith('god_clickup_lists'):
            return list(self._lists)
        if method == 'GET' and path.startswith('god_clickup_sync_state?scope=eq.list'):
            from urllib.parse import unquote
            lid = unquote(path.split('scope_id=eq.')[1].split('&')[0])
            ms = self._watermarks.get(lid, 0)
            return [{'last_synced_at_ms': ms}] if lid in self._watermarks else []
        if method == 'GET' and path.startswith('god_clickup_sync_state?scope=eq.bootstrap'):
            return list(self._bootstrap_rows)
        if method == 'POST' and path.startswith('god_clickup_sync_state'):
            self.state_writes.append(body)
            return [{**(body or {})}]
        if method == 'POST' and isinstance(body, dict):
            return [{**body}]
        return []


class MockClickUp:
    """Returns `pages` of tasks for the first list, empty after. Records the
    date_updated_gt passed (to assert incremental vs full)."""

    def __init__(self, pages_by_list=None):
        self.pages_by_list = pages_by_list or {}
        self.date_gt_seen = []

    def list_tasks(self, list_id, page=0, include_closed=True, subtasks=True,
                   date_updated_gt=None):
        self.date_gt_seen.append(date_updated_gt)
        pages = self.pages_by_list.get(list_id, [])
        return pages[page] if page < len(pages) else []


# Patch apply_task_snapshot so reconcile tests don't exercise the full applier.
@pytest.fixture(autouse=True)
def _stub_apply(monkeypatch):
    import clickup_apply
    monkeypatch.setattr(clickup_apply, 'apply_task_snapshot',
                        lambda t, **kw: {'outcome': 'applied', 'counters': {}})


def test_reconcile_advances_watermark():
    supa = MockSupa(lists=[{'clickup_list_id': 'L1'}], watermarks={'L1': 100})
    cu = MockClickUp(pages_by_list={'L1': [
        [{'id': 't1', 'date_updated': '500'}, {'id': 't2', 'date_updated': '900'}],
    ]})
    summ = reconcile_all(supa_fn=supa, clickup_fn=cu)
    assert summ['lists_synced'] == 1
    assert summ['tasks_applied'] == 2
    # watermark written = max(date_updated) = 900
    assert supa.state_writes[-1]['last_synced_at_ms'] == 900
    # incremental: date_updated_gt was the prior watermark (100)
    assert cu.date_gt_seen[0] == 100


def test_full_ignores_watermark():
    supa = MockSupa(lists=[{'clickup_list_id': 'L1'}], watermarks={'L1': 12345})
    cu = MockClickUp(pages_by_list={'L1': [[{'id': 't1', 'date_updated': '50'}]]})
    reconcile_all(supa_fn=supa, clickup_fn=cu, full=True)
    assert cu.date_gt_seen[0] is None  # full → no date filter


def test_per_list_error_isolated():
    class Boom(MockClickUp):
        def list_tasks(self, list_id, **kw):
            if list_id == 'BAD':
                raise RuntimeError('clickup 500')
            return super().list_tasks(list_id, **kw)
    supa = MockSupa(lists=[{'clickup_list_id': 'BAD'}, {'clickup_list_id': 'L1'}])
    cu = Boom(pages_by_list={'L1': [[{'id': 't1', 'date_updated': '10'}]]})
    summ = reconcile_all(supa_fn=supa, clickup_fn=cu)
    assert summ['lists_errored'] == 1
    assert summ['lists_synced'] == 1  # the good list still processed
    assert summ['errors'][0]['list_id'] == 'BAD'


def test_find_stuck_detects_explicit_and_stale():
    now = datetime.now(timezone.utc)
    old = (now - timedelta(minutes=45)).isoformat()
    fresh = (now - timedelta(minutes=2)).isoformat()
    rows = [
        {'scope_id': 'job-stuck', 'last_run_at': fresh, 'metadata': {'outcome': 'stuck'}},
        {'scope_id': 'job-stale', 'last_run_at': old, 'metadata': {'outcome': 'running'}},
        {'scope_id': 'job-fresh', 'last_run_at': fresh, 'metadata': {'outcome': 'running'}},
        {'scope_id': 'job-done', 'last_run_at': old, 'metadata': {'outcome': 'finished'}},
        {'scope_id': 'probe:abc', 'last_run_at': old, 'metadata': {'outcome': 'running'}},
    ]
    supa = MockSupa(bootstrap_rows=rows)
    stuck = find_stuck_bootstraps(supa, stale_minutes=30)
    assert set(stuck) == {'job-stuck', 'job-stale'}


def test_consume_stuck_resumes_each():
    now = datetime.now(timezone.utc)
    rows = [{'scope_id': 'job-stuck', 'last_run_at': now.isoformat(),
             'metadata': {'outcome': 'stuck'}}]
    supa = MockSupa(bootstrap_rows=rows)
    resumed = []
    out = consume_stuck(supa_fn=supa, resume_fn=lambda jid: resumed.append(jid))
    assert resumed == ['job-stuck']
    assert out['resumed'] == ['job-stuck']
