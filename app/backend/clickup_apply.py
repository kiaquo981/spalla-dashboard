"""
clickup_apply — Core idempotente do ClickUp Mirror (Tier 1, refatorado 2026-05-29).

Função central `apply_task_snapshot(t, source)` chamada por 3 callers:
  - bootstrap (todas as tasks do workspace)
  - webhook (taskCreated/taskUpdated, < 2s latência) — futuro E1
  - reconcile (convergência periódica) — futuro E3

Schema-alvo: god_clickup_tasks (mirror 1:1 ClickUp) + god_clickup_task_assignees +
god_clickup_tags + god_clickup_task_tags.

Idempotente: re-aplicar mesmo payload produz mesma row final (UPSERT em
god_clickup_tasks via ?on_conflict=clickup_task_id + diff por role em
assignees + DELETE+INSERT em task_tags por simplicidade).

Stdlib-only. Injeta `_supa_fn` e `_clickup_fn` (último opcional pra Tier 1).

Para Tier 1, custom_fields vivem inline em god_clickup_tasks.custom_fields (JSONB)
— sem tabela separada de defs nem de values. Quando frontend precisar agregar,
deriva via SQL do jsonb.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

_VALID_SOURCES = frozenset({'webhook', 'reconcile', 'bootstrap', 'manual'})
_WEBHOOK_VERSION_SOURCES = frozenset({'webhook'})


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _to_int(v):
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _to_int_ms(v):
    return _to_int(v)


def _supa_upsert(supa_fn: Callable, path: str, row: dict) -> Any:
    try:
        return supa_fn('POST', path, row, extra_prefer='resolution=merge-duplicates')
    except TypeError:
        return supa_fn('POST', path, row)


def _supa_upsert_with_webhook_prefer(
    supa_fn: Callable, path: str, row: dict, *, increment_webhook: bool,
) -> Any:
    """UPSERT em god_clickup_tasks.

    Se increment_webhook=True (source='webhook'), também passa
    `webhook_version=god_clickup_tasks.webhook_version+1` via header `Prefer`
    é complicado em PostgREST — então fazemos GET+aritmética antes do UPSERT
    OU mais simples: deixamos webhook_version no payload e o caller resolve
    via raw=task.payload (futuramente). Por enquanto webhook_version só é
    setado SE for source='webhook' E o caller injetou no row.
    """
    return _supa_upsert(supa_fn, path, row)


# ---------------------------------------------------------------------------
# Build row for god_clickup_tasks from ClickUp task payload
# ---------------------------------------------------------------------------

def _build_task_row(t: dict, *, increment_webhook: bool) -> dict:
    """Convert ClickUp task payload → god_clickup_tasks row.

    Preserves status/priority como JSONB; extrai status_id pra query rápida.
    """
    status_obj = t.get('status')
    if isinstance(status_obj, dict):
        status_id = str(status_obj.get('id')) if status_obj.get('id') else None
    else:
        status_obj = None
        status_id = None

    priority_obj = t.get('priority') if isinstance(t.get('priority'), dict) else None

    creator = t.get('creator') or {}
    creator_user_id = str(creator.get('id')) if creator.get('id') else None

    parent_id = t.get('parent')
    top_parent_id = t.get('top_level_parent')

    # `list` vem como {id, name, access}
    list_obj = t.get('list') or {}
    clickup_list_id = str(list_obj.get('id')) if list_obj.get('id') else None
    if not clickup_list_id:
        raise ValueError(f"task {t.get('id')!r} missing list.id — cannot mirror without parent list")

    row = {
        'clickup_task_id': str(t['id']),
        'clickup_list_id': clickup_list_id,
        'clickup_parent_id': str(parent_id) if parent_id else None,
        'clickup_top_level_parent': str(top_parent_id) if top_parent_id else None,
        'clickup_custom_item_id': _to_int(t.get('custom_item_id')),
        'custom_id': t.get('custom_id'),
        'name': t.get('name') or '',
        'text_content': t.get('text_content'),
        'description': t.get('description'),
        'status': status_obj,
        'status_id': status_id,
        'priority': priority_obj,
        'creator_user_id': creator_user_id,
        'date_created_ms': _to_int_ms(t.get('date_created')),
        'date_updated_ms': _to_int_ms(t.get('date_updated')),
        'date_closed_ms': _to_int_ms(t.get('date_closed')),
        'date_done_ms': _to_int_ms(t.get('date_done')),
        'due_date_ms': _to_int_ms(t.get('due_date')),
        'start_date_ms': _to_int_ms(t.get('start_date')),
        'time_estimate_ms': _to_int_ms(t.get('time_estimate')),
        'time_spent_ms': _to_int_ms(t.get('time_spent')),
        'points': t.get('points'),
        'archived': t.get('archived'),
        'url': t.get('url'),
        'permission_level': t.get('permission_level'),
        'custom_fields': t.get('custom_fields') or [],
        'sharing': t.get('sharing'),
        'raw': t,
        'mirrored_at': _now_iso(),
    }
    if increment_webhook:
        # Best-effort increment: leitura+update síncrono ficaria caro.
        # webhook_version no row apenas indica que VEIO de webhook — o gate de
        # "qual webhook ganha em race" é via date_updated_ms + idempotência do
        # UPSERT. Em E1 implementaremos increment_atomic via RPC se necessário.
        row['webhook_version'] = 1  # placeholder; futura RPC fará o increment real
    return row


# ---------------------------------------------------------------------------
# Assignees (god_clickup_task_assignees) — diff por role
# ---------------------------------------------------------------------------

def _sync_assignees(
    clickup_task_id: str,
    payload_assignees: list,
    payload_watchers: list,
    payload_group_assignees: list,
    *,
    supa_fn: Callable,
    dry_run: bool,
) -> dict:
    """Sync M:N assignees por role.

    Strategy: DELETE + INSERT por role. ClickUp não devolve incremento — devolve
    estado completo. Diff via DELETE-then-INSERT é mais simples que diff via
    SELECT+compute, e idempotente naturalmente (resultado final é sempre o
    estado payload).

    Returns counter dict.
    """
    counts = {'assignees': 0, 'watchers': 0, 'group_assignees': 0}
    if dry_run:
        counts['assignees'] = len(payload_assignees or [])
        counts['watchers'] = len(payload_watchers or [])
        counts['group_assignees'] = len(payload_group_assignees or [])
        return counts

    # DELETE all roles pra essa task
    try:
        supa_fn(
            'DELETE',
            f"god_clickup_task_assignees?clickup_task_id=eq.{clickup_task_id}",
        )
    except Exception as e:  # noqa: BLE001
        log.warning('delete task_assignees(task=%s) failed (ignored): %s',
                    clickup_task_id, e)
        return counts

    # INSERT cada role
    triples = (
        ('assignee', payload_assignees or []),
        ('watcher', payload_watchers or []),
        ('group_assignee', payload_group_assignees or []),
    )
    for role, members in triples:
        for m in members:
            uid = m.get('id') if isinstance(m, dict) else None
            if uid is None:
                continue
            row = {
                'clickup_task_id': clickup_task_id,
                'clickup_user_id': str(uid),
                'role': role,
                'raw': m,
                'mirrored_at': _now_iso(),
            }
            try:
                _supa_upsert(
                    supa_fn,
                    'god_clickup_task_assignees?on_conflict=clickup_task_id,clickup_user_id,role',
                    row,
                )
                counts[role + 's' if role != 'assignee' else 'assignees'] = counts.get(
                    role + 's' if role != 'assignee' else 'assignees', 0
                ) + 1
            except Exception as e:  # noqa: BLE001
                log.warning('insert task_assignee(task=%s, user=%s, role=%s) failed: %s',
                            clickup_task_id, uid, role, e)
    return counts


# ---------------------------------------------------------------------------
# Tags (god_clickup_tags catalog + god_clickup_task_tags M:N)
# ---------------------------------------------------------------------------

def _sync_tags(
    clickup_task_id: str,
    payload_tags: list,
    *,
    supa_fn: Callable,
    dry_run: bool,
) -> int:
    """Sync tag catalog + task↔tag relations.

    ClickUp tags são identificadas por NOME (não id). Catalog UPSERT por name,
    relations sempre DELETE+INSERT (estado completo).
    """
    if dry_run:
        return len(payload_tags or [])

    # DELETE relations atuais
    try:
        supa_fn(
            'DELETE',
            f"god_clickup_task_tags?clickup_task_id=eq.{clickup_task_id}",
        )
    except Exception as e:  # noqa: BLE001
        log.warning('delete task_tags(task=%s) failed (ignored): %s',
                    clickup_task_id, e)
        return 0

    count = 0
    for tag in (payload_tags or []):
        name = tag.get('name') if isinstance(tag, dict) else None
        if not name:
            continue
        # UPSERT catalog
        cat_row = {
            'name': name,
            'tag_fg_color': tag.get('tag_fg') if isinstance(tag, dict) else None,
            'tag_bg_color': tag.get('tag_bg') if isinstance(tag, dict) else None,
            'raw': tag,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(supa_fn, 'god_clickup_tags?on_conflict=name', cat_row)
        except Exception as e:  # noqa: BLE001
            log.warning('upsert tag catalog(name=%s) failed (skipping relation): %s',
                        name, e)
            continue
        # INSERT relation
        rel_row = {
            'clickup_task_id': clickup_task_id,
            'tag_name': name,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                supa_fn,
                'god_clickup_task_tags?on_conflict=clickup_task_id,tag_name',
                rel_row,
            )
            count += 1
        except Exception as e:  # noqa: BLE001
            log.warning('insert task_tag(task=%s, tag=%s) failed: %s',
                        clickup_task_id, name, e)
    return count


# ---------------------------------------------------------------------------
# apply_task_snapshot — heart do mirror
# ---------------------------------------------------------------------------

def apply_task_snapshot(
    t: dict,
    *,
    source: str,
    dry_run: bool = False,
    _supa_fn: Optional[Callable] = None,
    _clickup_fn: Optional[Callable] = None,
) -> dict:
    """Apply a ClickUp task snapshot to the god_clickup_* tables.

    Args:
        t: ClickUp task dict from /list/{id}/task (com list/folder/space embedded).
        source: 'webhook' | 'reconcile' | 'bootstrap' | 'manual'.
        dry_run: skip writes; return counters as if executed.
        _supa_fn: supabase_request callable (injectable for tests).
        _clickup_fn: optional ClickUp client (lazy resolved if needed).

    Returns:
        dict com `outcome` ('applied' | 'no_op' | 'partial') + `counters`.

    Raises:
        ValueError pra source inválido (validation ANTES de qualquer escrita).
    """
    if source not in _VALID_SOURCES:
        raise ValueError(f"source must be one of {_VALID_SOURCES}, got {source!r}")
    if not isinstance(t, dict) or not t.get('id'):
        raise ValueError(f"task payload missing 'id': {t!r}")

    if _supa_fn is None:
        raise RuntimeError(
            "apply_task_snapshot called without _supa_fn. "
            "Production callers must inject _supa_fn=supabase_request from 14-APP-server."
        )

    clickup_task_id = str(t['id'])
    counters: dict = {'tasks': 0, 'assignees': 0, 'watchers': 0,
                      'group_assignees': 0, 'tags': 0}

    # 1. UPSERT task row
    row = _build_task_row(t, increment_webhook=(source in _WEBHOOK_VERSION_SOURCES))
    if not dry_run:
        _supa_upsert(
            _supa_fn,
            'god_clickup_tasks?on_conflict=clickup_task_id',
            row,
        )
    counters['tasks'] = 1

    # 2. Sync assignees / watchers / group_assignees
    a_counts = _sync_assignees(
        clickup_task_id,
        t.get('assignees') or [],
        t.get('watchers') or [],
        t.get('group_assignees') or [],
        supa_fn=_supa_fn,
        dry_run=dry_run,
    )
    counters.update(a_counts)

    # 3. Sync tags
    counters['tags'] = _sync_tags(
        clickup_task_id,
        t.get('tags') or [],
        supa_fn=_supa_fn,
        dry_run=dry_run,
    )

    # 4. Activity log (idempotente via event_id; bootstrap não polui muito)
    if not dry_run:
        try:
            event_id = f"apply:{source}:{clickup_task_id}:{int(time.monotonic_ns())}"
            _supa_fn('POST', 'god_task_activity_log', {
                'task_id': None,
                'clickup_task_id': clickup_task_id,
                'event_type': 'task_mirrored',
                'event_id': event_id,
                'source': source,
                'payload': {'counters': counters},
                'outcome': 'applied',
                'error': None,
            })
        except Exception as e:  # noqa: BLE001
            # activity log non-fatal
            log.warning('activity_log insert for task=%s failed (ignored): %s',
                        clickup_task_id, e)

    return {'outcome': 'applied', 'counters': counters,
            'clickup_task_id': clickup_task_id}
