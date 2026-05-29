"""ClickUp API v2 — WRITE operations (webhook register/delete).

The read-only client (`clickup_client.ClickUpClient`) intentionally exposes only
GET. Write operations live here, isolated, so the read path stays auditable. We
reuse the singleton client's token + token-bucket so the 90 req/min limit is
shared across read and write (matches SPEC §5.4: one bucket for bootstrap +
reconcile + admin).

Story: E1 (EPIC-CLICKUP-MIRROR). stdlib-only.
"""

from __future__ import annotations

import json
import time
import urllib.request
import urllib.error
from typing import Optional

from clickup_client import get_client

_BASE = 'https://api.clickup.com/api/v2'

# Webhook events we register for. MUST match ClickUp's VALID event names exactly
# — an invalid name makes ClickUp reject the whole create call with HTTP 400.
# `taskStartDateUpdated` and `taskCustomFieldUpdated` are NOT valid ClickUp webhook
# events (verified against developer.clickup.com/docs/webhooks) — start-date and
# custom-field changes still arrive via taskUpdated and/or are caught by reconcile.
ALL_EVENTS = [
    'taskCreated', 'taskUpdated', 'taskDeleted',
    'taskPriorityUpdated', 'taskStatusUpdated',
    'taskAssigneeUpdated', 'taskDueDateUpdated',
    'taskTimeEstimateUpdated', 'taskTimeTrackedUpdated',
    'taskMoved', 'taskCommentPosted', 'taskCommentUpdated',
    'taskTagUpdated',
    'listCreated', 'listUpdated', 'listDeleted',
    'folderCreated', 'folderUpdated', 'folderDeleted',
    'spaceCreated', 'spaceUpdated', 'spaceDeleted',
]


def _request(method: str, path: str, body: Optional[dict] = None,
             *, retries: int = 3, _client=None) -> dict:
    """Issue a write request to ClickUp, sharing the read client's token bucket.

    Honours 429 (X-RateLimit-Reset) and retries 5xx with exponential backoff —
    same policy as ClickUpClient._get.
    """
    client = _client or get_client()
    url = f"{_BASE}{path}"
    payload = json.dumps(body).encode() if body is not None else None
    for attempt in range(max(1, retries)):
        client.bucket.consume(1)
        try:
            req = urllib.request.Request(
                url, data=payload, method=method,
                headers={
                    'Authorization': client.token,
                    'Content-Type': 'application/json',
                },
            )
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    wait = int(e.headers.get('X-RateLimit-Reset', 60))
                except (TypeError, ValueError):
                    wait = 60
                time.sleep(min(wait, 120))
                continue
            if e.code >= 500 and attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue
            raise
    return {}


def list_webhooks(team_id: Optional[str] = None, *, _client=None) -> list:
    """Mirror of client.list_webhooks (kept here so admin flows import one module)."""
    client = _client or get_client()
    return client.list_webhooks(team_id)


def register_webhook(endpoint: str, secret: str,
                     events: Optional[list] = None,
                     team_id: Optional[str] = None,
                     *, _client=None) -> dict:
    """POST /team/{id}/webhook — create a webhook pointing at `endpoint`.

    ClickUp signs each delivery with HMAC-SHA256 of the raw body using `secret`,
    sent in the `X-Signature` header. Returns the ClickUp response (`{id, webhook}`).
    """
    client = _client or get_client()
    tid = team_id or client.team_id
    body = {
        'endpoint': endpoint,
        'events': events or ALL_EVENTS,
        'secret': secret,
    }
    return _request('POST', f"/team/{tid}/webhook", body, _client=client)


def delete_webhook(webhook_id: str, *, _client=None) -> dict:
    """DELETE /webhook/{id}."""
    return _request('DELETE', f"/webhook/{webhook_id}", _client=_client)
