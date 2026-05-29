"""Tests for clickup_webhook (E1) — HMAC verify, dedupe, dispatch.

Covers:
- verify_signature: valid hex HMAC passes, tampered/empty fails, constant-time
- dedupe via god_task_activity_log.event_id (second identical event → deduped)
- task event → re-fetch (include_attachments=True) + apply_task_snapshot
- taskDeleted → PATCH archived=true, no re-fetch
- comment event → list_comments + apply_comments
- list event → get_list + upsert god_clickup_lists
- missing event → no_op
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from clickup_webhook import verify_signature, process_webhook_event  # noqa: E402


class MockSupa:
    """Simulates PostgREST. Tracks activity_log event_ids to emulate UNIQUE dedupe."""

    def __init__(self):
        self.calls = []
        self._seen_event_ids = set()
        self._next_id = 1

    def __call__(self, method, path, body=None, **kwargs):
        self.calls.append({'method': method, 'path': path, 'body': body})
        # Dedupe SELECT against activity_log
        if method == 'GET' and path.startswith('god_task_activity_log?event_id=eq.'):
            ev = path.split('event_id=eq.')[1].split('&')[0]
            from urllib.parse import unquote
            ev = unquote(ev)
            return [{'id': 999}] if ev in self._seen_event_ids else []
        if method == 'POST' and path.startswith('god_task_activity_log'):
            if isinstance(body, dict) and body.get('event_id'):
                self._seen_event_ids.add(body['event_id'])
            rid = self._next_id
            self._next_id += 1
            return [{'id': rid, **(body or {})}]
        if method == 'POST' and isinstance(body, dict):
            return [{**body}]
        return []

    def writes_to(self, prefix):
        return [c for c in self.calls
                if c['method'] in ('POST', 'PATCH', 'PUT') and c['path'].startswith(prefix)]

    def patches_to(self, prefix):
        return [c for c in self.calls
                if c['method'] == 'PATCH' and c['path'].startswith(prefix)]


class MockClickUp:
    def __init__(self):
        self.get_task_calls = []
        self.list_comments_calls = []
        self.get_list_calls = []

    def get_task(self, task_id, include_subtasks=True, include_attachments=False):
        self.get_task_calls.append(
            {'task_id': task_id, 'include_attachments': include_attachments})
        return {
            'id': task_id, 'name': 'T', 'status': {'status': 'open'},
            'list': {'id': 'L1'},
            'attachments': [{'id': 'att1', 'title': 'f.pdf'}],
            'assignees': [], 'tags': [], 'checklists': [],
            'dependencies': [], 'linked_tasks': [],
            'date_updated': '1700000000000',
        }

    def list_comments(self, task_id):
        self.list_comments_calls.append(task_id)
        return [{'id': 'c1', 'comment_text': 'hi', 'date': '1700000000000'}]

    def get_list(self, list_id):
        self.get_list_calls.append(list_id)
        return {'id': list_id, 'name': 'L', 'space': {'id': 'sp1'},
                'folder': {'id': 'fo1', 'hidden': False}}


def _sig(body_bytes, secret):
    return hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()


# ---- verify_signature ----

def test_verify_signature_valid():
    secret = 'topsecret'
    body = b'{"event":"taskUpdated"}'
    assert verify_signature(body, _sig(body, secret), secret) is True


def test_verify_signature_tampered():
    secret = 'topsecret'
    body = b'{"event":"taskUpdated"}'
    sig = _sig(b'{"event":"other"}', secret)
    assert verify_signature(body, sig, secret) is False


def test_verify_signature_empty_secret_or_sig():
    assert verify_signature(b'x', 'abc', '') is False
    assert verify_signature(b'x', '', 'secret') is False


# ---- dedupe ----

def test_dedupe_second_identical_event():
    supa, cu = MockSupa(), MockClickUp()
    payload = {'event': 'taskUpdated', 'webhook_id': 'wh1',
               'task_id': 't1', 'history_items': [{'id': 'h1'}]}
    r1 = process_webhook_event(payload, supa_fn=supa, clickup_fn=cu)
    assert r1['outcome'] == 'applied'
    r2 = process_webhook_event(payload, supa_fn=supa, clickup_fn=cu)
    assert r2['outcome'] == 'deduped'
    # get_task only called once (second was deduped before dispatch)
    assert len(cu.get_task_calls) == 1


# ---- task event dispatch ----

def test_task_event_refetches_with_attachments_and_applies():
    supa, cu = MockSupa(), MockClickUp()
    payload = {'event': 'taskStatusUpdated', 'webhook_id': 'wh1',
               'task_id': 't42', 'history_items': [{'id': 'h9'}]}
    r = process_webhook_event(payload, supa_fn=supa, clickup_fn=cu)
    assert r['outcome'] == 'applied'
    # include_attachments must be True (fixes the bulk-endpoint gap)
    assert cu.get_task_calls[0]['include_attachments'] is True
    # apply_task_snapshot wrote the task row
    assert supa.writes_to('god_clickup_tasks')


def test_task_deleted_archives_without_refetch():
    supa, cu = MockSupa(), MockClickUp()
    payload = {'event': 'taskDeleted', 'webhook_id': 'wh1',
               'task_id': 'tDel', 'history_items': [{'id': 'hd'}]}
    r = process_webhook_event(payload, supa_fn=supa, clickup_fn=cu)
    assert r['outcome'] == 'applied'
    assert r['action'] == 'archived'
    assert len(cu.get_task_calls) == 0
    patches = supa.patches_to('god_clickup_tasks')
    assert patches and patches[0]['body'].get('archived') is True


# ---- comment event ----

def test_comment_event_fetches_and_applies_comments():
    supa, cu = MockSupa(), MockClickUp()
    payload = {'event': 'taskCommentPosted', 'webhook_id': 'wh1',
               'task_id': 'tc', 'history_items': [{'id': 'hc'}]}
    r = process_webhook_event(payload, supa_fn=supa, clickup_fn=cu)
    assert r['outcome'] == 'applied'
    assert cu.list_comments_calls == ['tc']
    assert supa.writes_to('god_clickup_task_comments')


# ---- list event ----

def test_list_event_upserts_list():
    supa, cu = MockSupa(), MockClickUp()
    payload = {'event': 'listUpdated', 'webhook_id': 'wh1',
               'list_id': 'L7', 'history_items': [{'id': 'hl'}]}
    r = process_webhook_event(payload, supa_fn=supa, clickup_fn=cu)
    assert r['outcome'] == 'applied'
    assert cu.get_list_calls == ['L7']
    assert supa.writes_to('god_clickup_lists')


# ---- no-op ----

def test_missing_event_is_no_op():
    supa, cu = MockSupa(), MockClickUp()
    r = process_webhook_event({'task_id': 'x'}, supa_fn=supa, clickup_fn=cu)
    assert r['outcome'] == 'no_op'
