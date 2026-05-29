"""ClickUp reconciliation (E3) — watermark catch-up + stuck-bootstrap recovery.

Two jobs, both driven by the 15-min cron (POST /api/cron/clickup-reconcile):

  reconcile_all(): per-list incremental catch-up. For each mirrored list, read the
    watermark from god_clickup_sync_state (scope='list'), pull only tasks with
    date_updated_gt=watermark, and feed each through apply_task_snapshot(
    source='reconcile') — the SAME idempotent applier as bootstrap + webhook.
    Advances the watermark to max(date_updated) seen. This is the safety net for
    anything the webhook missed (downtime, dropped delivery, degraded webhook).

  consume_stuck(): finds bootstrap jobs left in outcome='stuck' (E0.S11 — when a
    run aborted with lists_processed < lists_total) and dispatches a resume via the
    injected resume_fn. Closes the autonomy loop: a Railway restart mid-bootstrap
    no longer needs a human to re-trigger.

`full=True` ignores watermarks (Sunday deep reconcile, SPEC §5.3).
stdlib-only. supa_fn / clickup_fn injectable for tests.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional
from urllib.parse import quote


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def _upsert_list_state(supa_fn: Callable, list_id: str, last_ms: int,
                       *, events_replayed: int = 0, error: Optional[str] = None) -> None:
    """Write the per-list watermark to god_clickup_sync_state (scope='list')."""
    row = {
        'scope': 'list',
        'scope_id': str(list_id),
        'last_synced_at_ms': last_ms,
        'last_run_at': _now_iso(),
        'last_error': error,
        'events_replayed': events_replayed,
    }
    try:
        supa_fn('POST', 'god_clickup_sync_state?on_conflict=scope,scope_id', row,
                extra_prefer='resolution=merge-duplicates')
    except TypeError:
        supa_fn('POST', 'god_clickup_sync_state?on_conflict=scope,scope_id', row)


def _get_list_watermark(supa_fn: Callable, list_id: str) -> int:
    rows = supa_fn(
        'GET',
        f"god_clickup_sync_state?scope=eq.list&scope_id=eq.{quote(str(list_id))}"
        "&select=last_synced_at_ms&limit=1",
    )
    if isinstance(rows, list) and rows:
        return _to_int(rows[0].get('last_synced_at_ms'), 0)
    return 0


def reconcile_all(*, supa_fn: Callable, clickup_fn, dry_run: bool = False,
                  full: bool = False, max_pages: int = 50) -> dict:
    """Incremental (or full) catch-up across all mirrored lists.

    Returns a summary: lists scanned, tasks applied, per-list errors.
    """
    lists = supa_fn(
        'GET',
        "god_clickup_lists?select=clickup_list_id&archived=eq.false"
        "&clickup_list_id=not.is.null",
    )
    if not isinstance(lists, list):
        lists = []

    summary = {
        'lists_total': len(lists),
        'lists_synced': 0,
        'lists_errored': 0,
        'tasks_applied': 0,
        'errors': [],
        'full': full,
        'dry_run': dry_run,
    }

    for lst in lists:
        list_id = lst.get('clickup_list_id')
        if not list_id:
            continue
        last_ms = 0 if full else _get_list_watermark(supa_fn, list_id)
        max_ms = last_ms
        applied = 0
        try:
            page = 0
            while page < max_pages:
                tasks = clickup_fn.list_tasks(
                    list_id, page=page,
                    include_closed=True, subtasks=True,
                    date_updated_gt=(last_ms or None) if not full else None,
                )
                if not tasks:
                    break
                from clickup_apply import apply_task_snapshot  # noqa: E402
                for t in tasks:
                    apply_task_snapshot(t, source='reconcile', dry_run=dry_run,
                                        _supa_fn=supa_fn)
                    applied += 1
                    max_ms = max(max_ms, _to_int(t.get('date_updated'), max_ms))
                page += 1
            if not dry_run:
                _upsert_list_state(supa_fn, list_id, max_ms, events_replayed=applied)
            summary['lists_synced'] += 1
            summary['tasks_applied'] += applied
        except Exception as e:  # noqa: BLE001
            summary['lists_errored'] += 1
            summary['errors'].append({'list_id': list_id, 'error': str(e)})
            if not dry_run:
                _upsert_list_state(supa_fn, list_id, last_ms,
                                   events_replayed=applied, error=str(e))

    return summary


def find_stuck_bootstraps(supa_fn: Callable, *, stale_minutes: int = 30) -> list:
    """Return bootstrap job_ids that need a resume.

    A job is stuck if metadata.outcome == 'stuck' (E0.S11 explicit stamp), OR it is
    still 'running' but last_run_at is older than `stale_minutes` (crashed mid-run
    without stamping). Excludes probe rows.
    """
    rows = supa_fn(
        'GET',
        "god_clickup_sync_state?scope=eq.bootstrap"
        "&order=last_run_at.desc&limit=50"
        "&select=scope_id,last_run_at,metadata",
    )
    if not isinstance(rows, list):
        return []
    now = datetime.now(timezone.utc)
    stuck = []
    for row in rows:
        sid = row.get('scope_id') or ''
        if not sid or sid.startswith('probe:'):
            continue
        meta = row.get('metadata') or {}
        outcome = meta.get('outcome')
        if outcome == 'stuck':
            stuck.append(sid)
            continue
        if outcome == 'running':
            last_at = row.get('last_run_at')
            if not last_at:
                continue
            try:
                last_dt = datetime.fromisoformat(last_at.replace('Z', '+00:00'))
            except Exception:
                continue
            if (now - last_dt).total_seconds() > stale_minutes * 60:
                stuck.append(sid)
    return stuck


def consume_stuck(*, supa_fn: Callable, resume_fn: Callable,
                  stale_minutes: int = 30, dry_run: bool = False) -> dict:
    """Dispatch a resume for each stuck bootstrap job. `resume_fn(job_id)` is
    injected by the server (spawns run_bootstrap(resume=True) in a thread)."""
    stuck = find_stuck_bootstraps(supa_fn, stale_minutes=stale_minutes)
    resumed = []
    if not dry_run:
        for job_id in stuck:
            try:
                resume_fn(job_id)
                resumed.append(job_id)
            except Exception:  # noqa: BLE001
                pass
    return {'stuck_found': stuck, 'resumed': resumed if not dry_run else [],
            'dry_run': dry_run}
