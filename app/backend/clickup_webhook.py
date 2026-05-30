"""ClickUp webhook processing (E1) — HMAC verify + dedupe + dispatch.

Pipeline (SPEC §3.2, adapted to the god_clickup_* schema):
  1. verify_signature(raw_body, X-Signature, secret)  — constant-time HMAC-SHA256
  2. dedupe via god_task_activity_log.event_id (UNIQUE is the DB backstop)
  3. dispatch:
       • task* events      → re-fetch full task (include_attachments=True) and
                              apply_task_snapshot(source='webhook'). This is the
                              SAME idempotent applier bootstrap/reconcile use, so
                              there are no partial-update bugs — and the single-task
                              fetch DOES return attachments (the bulk endpoint does
                              not), closing the attachments gap from the smoke test.
       • taskDeleted       → mark archived=true (deleted tasks 404 on re-fetch).
       • comment events    → re-fetch comments + apply_comments.
       • list/folder/space → re-fetch + bootstrap upsert helpers.
  4. stamp activity_log row (processed_at / outcome / latency_ms).

There is NO anti-loop guard — Spalla never writes to ClickUp, so we never trigger
events ourselves (SPEC §3.3 note).

stdlib-only. Production callers inject `supa_fn` (supabase_request) and
`clickup_fn` (ClickUp read client). Both are injectable for tests.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Callable, Optional
from urllib.parse import quote

# Task events whose effect we capture by re-fetching + re-applying the whole task.
# Covers status/priority/assignee/dates/estimate/move/tag/custom-field/checklist/
# attachment/time-tracked — anything that mutates the task object.
TASK_REFETCH_EVENTS = frozenset({
    'taskCreated', 'taskUpdated',
    'taskPriorityUpdated', 'taskStatusUpdated',
    'taskAssigneeUpdated', 'taskDueDateUpdated', 'taskStartDateUpdated',
    'taskTimeEstimateUpdated', 'taskTimeTrackedUpdated',
    'taskMoved', 'taskTagUpdated', 'taskCustomFieldUpdated',
})
COMMENT_EVENTS = frozenset({'taskCommentPosted', 'taskCommentUpdated'})
LIST_EVENTS = frozenset({'listCreated', 'listUpdated', 'listDeleted'})
FOLDER_EVENTS = frozenset({'folderCreated', 'folderUpdated', 'folderDeleted'})
SPACE_EVENTS = frozenset({'spaceCreated', 'spaceUpdated', 'spaceDeleted'})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def verify_signature(body_bytes: bytes, provided_sig: str, secret: str) -> bool:
    """Constant-time compare of X-Signature against HMAC-SHA256(secret, raw_body).

    ClickUp computes the signature over the EXACT bytes it POSTed, so callers MUST
    pass the raw request body — never a re-serialized dict.
    """
    if not secret or not provided_sig:
        return False
    expected = hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided_sig.strip())


def _folder_id_from_list(lst: dict) -> Optional[str]:
    """ClickUp marks folderless lists with folder.hidden=true + a placeholder id."""
    folder = lst.get('folder') or {}
    if not folder or folder.get('hidden'):
        return None
    fid = folder.get('id')
    return str(fid) if fid else None


def _dispatch(event: str, payload: dict, *, task_id: str, list_id: str,
              folder_id: str, space_id: str,
              supa_fn: Callable, clickup_fn, dry_run: bool) -> dict:
    """Route one verified event to the right applier. Raises on hard failure
    (caught + logged by process_webhook_event)."""
    # Lazy imports — these modules import heavy siblings; keep webhook import cheap.
    from clickup_apply import apply_task_snapshot, apply_comments  # noqa: E402
    from clickup_bootstrap import (  # noqa: E402
        _upsert_lists, _upsert_folders, _upsert_spaces,
    )

    if event == 'taskDeleted':
        if not task_id:
            return {'outcome': 'no_op', 'reason': 'taskDeleted without task_id'}
        if not dry_run:
            supa_fn('PATCH', f"god_clickup_tasks?clickup_task_id=eq.{quote(task_id)}",
                    {'archived': True, 'mirrored_at': _now_iso()})
        return {'outcome': 'applied', 'action': 'archived', 'clickup_task_id': task_id}

    if event in TASK_REFETCH_EVENTS:
        if not task_id:
            return {'outcome': 'no_op', 'reason': 'task event without task_id'}
        t = clickup_fn.get_task(task_id, include_subtasks=True,
                                include_attachments=True)
        res = apply_task_snapshot(t, source='webhook', dry_run=dry_run,
                                  _supa_fn=supa_fn)
        return {'outcome': res.get('outcome', 'applied'),
                'counters': res.get('counters'), 'clickup_task_id': task_id}

    if event in COMMENT_EVENTS:
        if not task_id:
            return {'outcome': 'no_op', 'reason': 'comment event without task_id'}
        comments = clickup_fn.list_comments(task_id)
        res = apply_comments(task_id, comments, dry_run=dry_run, _supa_fn=supa_fn)
        return {'outcome': 'applied', 'counters': res.get('counters'),
                'clickup_task_id': task_id}

    if event in LIST_EVENTS:
        if not list_id:
            return {'outcome': 'no_op', 'reason': 'list event without list_id'}
        if event == 'listDeleted':
            if not dry_run:
                supa_fn('PATCH', f"god_clickup_lists?clickup_list_id=eq.{quote(list_id)}",
                        {'archived': True, 'mirrored_at': _now_iso()})
            return {'outcome': 'applied', 'action': 'archived', 'clickup_list_id': list_id}
        lst = clickup_fn.get_list(list_id)
        sp = (lst.get('space') or {}).get('id') or space_id
        n = _upsert_lists([lst], str(sp) if sp else '', _folder_id_from_list(lst),
                          dry_run, supa_fn)
        return {'outcome': 'applied', 'lists': n, 'clickup_list_id': list_id}

    if event in FOLDER_EVENTS:
        if not folder_id:
            return {'outcome': 'no_op', 'reason': 'folder event without folder_id'}
        if event == 'folderDeleted':
            if not dry_run:
                supa_fn('PATCH', f"god_clickup_folders?clickup_folder_id=eq.{quote(folder_id)}",
                        {'archived': True, 'mirrored_at': _now_iso()})
            return {'outcome': 'applied', 'action': 'archived', 'clickup_folder_id': folder_id}
        fol = clickup_fn.get_folder(folder_id)
        sp = (fol.get('space') or {}).get('id') or space_id
        n = _upsert_folders([fol], str(sp) if sp else '', dry_run, supa_fn)
        return {'outcome': 'applied', 'folders': n, 'clickup_folder_id': folder_id}

    if event in SPACE_EVENTS:
        if not space_id:
            return {'outcome': 'no_op', 'reason': 'space event without space_id'}
        if event == 'spaceDeleted':
            if not dry_run:
                supa_fn('PATCH', f"god_clickup_spaces?clickup_space_id=eq.{quote(space_id)}",
                        {'archived': True, 'mirrored_at': _now_iso()})
            return {'outcome': 'applied', 'action': 'archived', 'clickup_space_id': space_id}
        sp = clickup_fn.get_space(space_id)
        n = _upsert_spaces([sp], dry_run, supa_fn)
        return {'outcome': 'applied', 'spaces': n, 'clickup_space_id': space_id}

    return {'outcome': 'no_op', 'reason': f'unhandled event {event}'}


def process_webhook_event(payload: dict, *, supa_fn: Callable, clickup_fn,
                          dry_run: bool = False) -> dict:
    """Dedupe + dispatch one ClickUp webhook payload. Signature MUST be verified
    by the caller BEFORE calling this (verify_signature).

    Returns dict with `outcome` ∈ {applied, no_op, deduped, error}.
    """
    event = (payload.get('event') or '').strip()
    if not event:
        return {'outcome': 'no_op', 'reason': 'missing event'}

    webhook_id = payload.get('webhook_id') or ''
    history = payload.get('history_items') or []
    hist0_id = history[0].get('id') if (history and isinstance(history[0], dict)) else None
    task_id = str(payload.get('task_id') or '')
    list_id = str(payload.get('list_id') or '')
    folder_id = str(payload.get('folder_id') or '')
    space_id = str(payload.get('space_id') or '')
    subject = task_id or list_id or folder_id or space_id or 'na'
    event_id = f"{webhook_id}:{hist0_id or event}:{subject}"

    # 1. Dedupe — SELECT first (UNIQUE constraint is the DB backstop for races).
    try:
        existing = supa_fn(
            'GET',
            f"god_task_activity_log?event_id=eq.{quote(event_id)}&select=id&limit=1",
        )
        if existing:
            return {'outcome': 'deduped', 'event_id': event_id}
    except Exception:
        pass  # dedupe is best-effort; UNIQUE still protects the INSERT

    # 2. Record the received event.
    log_id = None
    if not dry_run:
        try:
            inserted = supa_fn('POST', 'god_task_activity_log', {
                'task_id': None,
                'clickup_task_id': task_id or None,
                'event_type': event,
                'event_id': event_id,
                'source': 'webhook',
                'payload': payload,
                'outcome': None,
            })
            if isinstance(inserted, list) and inserted:
                log_id = inserted[0].get('id')
        except Exception:
            # UNIQUE violation = concurrent dupe → treat as deduped.
            return {'outcome': 'deduped', 'event_id': event_id}

    # 3. Dispatch.
    t0 = time.monotonic()
    error = None
    try:
        result = _dispatch(event, payload, task_id=task_id, list_id=list_id,
                           folder_id=folder_id, space_id=space_id,
                           supa_fn=supa_fn, clickup_fn=clickup_fn, dry_run=dry_run)
        outcome = result.get('outcome', 'applied')
    except Exception as e:  # noqa: BLE001
        error = str(e)
        outcome = 'error'
        result = {'outcome': 'error', 'error': error}
    latency_ms = int((time.monotonic() - t0) * 1000)

    # 4. Stamp the log row.
    if log_id is not None and not dry_run:
        try:
            supa_fn('PATCH', f"god_task_activity_log?id=eq.{log_id}", {
                'processed_at': _now_iso(),
                'outcome': outcome,
                'error': error,
                'latency_ms': latency_ms,
            })
        except Exception:
            pass

    result['event_id'] = event_id
    result['outcome'] = outcome
    result['latency_ms'] = latency_ms
    return result
