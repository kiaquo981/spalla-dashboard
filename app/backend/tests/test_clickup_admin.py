"""Tests for clickup_admin (E1) — webhook register/delete write ops.

Covers:
- ALL_EVENTS includes the core task + structure events
- register_webhook POSTs to /team/{id}/webhook with endpoint+events+secret
- delete_webhook DELETEs /webhook/{id}
We monkeypatch clickup_admin._request to capture the call without HTTP.
"""

from __future__ import annotations

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import clickup_admin  # noqa: E402


class _FakeClient:
    token = 'pk_test'
    team_id = 'TEAM9'


def test_all_events_has_core():
    for ev in ('taskCreated', 'taskUpdated', 'taskDeleted',
               'taskStatusUpdated', 'taskCommentPosted',
               'listCreated', 'folderCreated', 'spaceCreated'):
        assert ev in clickup_admin.ALL_EVENTS


def test_register_webhook_builds_post(monkeypatch):
    captured = {}

    def fake_request(method, path, body=None, **kw):
        captured.update(method=method, path=path, body=body)
        return {'id': 'wh_new', 'webhook': {'id': 'wh_new'}}

    monkeypatch.setattr(clickup_admin, '_request', fake_request)
    res = clickup_admin.register_webhook(
        'https://x.app/api/clickup/webhook', 'sekret',
        team_id='TEAM9', _client=_FakeClient())
    assert captured['method'] == 'POST'
    assert captured['path'] == '/team/TEAM9/webhook'
    assert captured['body']['endpoint'] == 'https://x.app/api/clickup/webhook'
    assert captured['body']['secret'] == 'sekret'
    assert 'taskUpdated' in captured['body']['events']
    assert res['id'] == 'wh_new'


def test_delete_webhook_builds_delete(monkeypatch):
    captured = {}

    def fake_request(method, path, body=None, **kw):
        captured.update(method=method, path=path)
        return {}

    monkeypatch.setattr(clickup_admin, '_request', fake_request)
    clickup_admin.delete_webhook('wh_old', _client=_FakeClient())
    assert captured['method'] == 'DELETE'
    assert captured['path'] == '/webhook/wh_old'
