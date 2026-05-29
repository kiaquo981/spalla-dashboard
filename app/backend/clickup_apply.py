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
# Tier 2 — Attachments inline (god_clickup_task_attachments)
# ---------------------------------------------------------------------------

def _sync_attachments(
    clickup_task_id: str,
    payload_attachments: list,
    *,
    supa_fn: Callable,
    dry_run: bool,
) -> int:
    """Sync inline task.attachments[] → god_clickup_task_attachments.

    DELETE+INSERT por task (estado completo do payload).
    """
    if dry_run:
        return len(payload_attachments or [])

    try:
        supa_fn(
            'DELETE',
            f"god_clickup_task_attachments?clickup_task_id=eq.{clickup_task_id}",
        )
    except Exception as e:  # noqa: BLE001
        log.warning('delete task_attachments(task=%s) failed (ignored): %s',
                    clickup_task_id, e)
        return 0

    count = 0
    for att in (payload_attachments or []):
        if not isinstance(att, dict):
            continue
        att_id = att.get('id')
        if att_id is None:
            continue
        uploader = att.get('user') or {}
        row = {
            'clickup_attachment_id': str(att_id),
            'clickup_task_id': clickup_task_id,
            'title': att.get('title'),
            'extension': att.get('extension'),
            'thumbnail_small': att.get('thumbnail_small'),
            'thumbnail_medium': att.get('thumbnail_medium'),
            'thumbnail_large': att.get('thumbnail_large'),
            'url': att.get('url'),
            'url_w_query': att.get('url_w_query'),
            'uploaded_by_user_id': str(uploader.get('id')) if isinstance(uploader, dict) and uploader.get('id') else None,
            'size': _to_int(att.get('size')),
            'mimetype': att.get('mimetype'),
            'date_ms': _to_int_ms(att.get('date')),
            'is_folder': att.get('is_folder'),
            'parent_comment_id': (str(att.get('parent_comment_id'))
                                  if att.get('parent_comment_id') else None),
            'raw': att,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                supa_fn,
                'god_clickup_task_attachments?on_conflict=clickup_attachment_id',
                row,
            )
            count += 1
        except Exception as e:  # noqa: BLE001
            log.warning('insert task_attachment(task=%s, att=%s) failed: %s',
                        clickup_task_id, att_id, e)
    return count


# ---------------------------------------------------------------------------
# Tier 2 — Checklists + items (inline em task.checklists[])
# ---------------------------------------------------------------------------

def _sync_checklists(
    clickup_task_id: str,
    payload_checklists: list,
    *,
    supa_fn: Callable,
    dry_run: bool,
) -> dict:
    """Sync inline task.checklists[] (+ items[]) → god_clickup_task_checklists*.

    Strategy: DELETE all checklists pra essa task (ON DELETE CASCADE limpa items)
    + UPSERT checklists + UPSERT items. Idempotente.
    """
    counts = {'checklists': 0, 'checklist_items': 0}
    if dry_run:
        counts['checklists'] = len(payload_checklists or [])
        for c in (payload_checklists or []):
            counts['checklist_items'] += len((c.get('items') or []) if isinstance(c, dict) else [])
        return counts

    try:
        supa_fn(
            'DELETE',
            f"god_clickup_task_checklists?clickup_task_id=eq.{clickup_task_id}",
        )
    except Exception as e:  # noqa: BLE001
        log.warning('delete task_checklists(task=%s) failed (ignored): %s',
                    clickup_task_id, e)
        return counts

    for cl in (payload_checklists or []):
        if not isinstance(cl, dict):
            continue
        cl_id = cl.get('id')
        if cl_id is None:
            continue
        creator = cl.get('creator')
        # ClickUp pode mandar creator como objeto OU como int (user id puro).
        if isinstance(creator, dict):
            creator_user_id = str(creator.get('id')) if creator.get('id') else None
        elif creator is not None:
            creator_user_id = str(creator)
        else:
            creator_user_id = None
        cl_row = {
            'clickup_checklist_id': str(cl_id),
            'clickup_task_id': clickup_task_id,
            'name': cl.get('name'),
            'orderindex': cl.get('orderindex'),
            'creator_user_id': creator_user_id,
            'resolved_count': _to_int(cl.get('resolved')),
            'unresolved_count': _to_int(cl.get('unresolved')),
            'date_created_ms': _to_int_ms(cl.get('date_created')),
            'raw': cl,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                supa_fn,
                'god_clickup_task_checklists?on_conflict=clickup_checklist_id',
                cl_row,
            )
            counts['checklists'] += 1
        except Exception as e:  # noqa: BLE001
            log.warning('insert task_checklist(task=%s, cl=%s) failed: %s',
                        clickup_task_id, cl_id, e)
            continue

        for item in (cl.get('items') or []):
            if not isinstance(item, dict):
                continue
            item_id = item.get('id')
            if item_id is None:
                continue
            assignee = item.get('assignee') if isinstance(item.get('assignee'), dict) else None
            it_row = {
                'clickup_checklist_item_id': str(item_id),
                'clickup_checklist_id': str(cl_id),
                'clickup_task_id': clickup_task_id,
                'name': item.get('name'),
                'orderindex': item.get('orderindex'),
                'assignee_user_id': (str(assignee.get('id'))
                                     if assignee and assignee.get('id') else None),
                'resolved': item.get('resolved'),
                'parent_item_id': (str(item.get('parent'))
                                   if item.get('parent') else None),
                'date_created_ms': _to_int_ms(item.get('date_created')),
                'raw': item,
                'mirrored_at': _now_iso(),
            }
            try:
                _supa_upsert(
                    supa_fn,
                    'god_clickup_task_checklist_items?on_conflict=clickup_checklist_item_id',
                    it_row,
                )
                counts['checklist_items'] += 1
            except Exception as e:  # noqa: BLE001
                log.warning('insert checklist_item(cl=%s, item=%s) failed: %s',
                            cl_id, item_id, e)
    return counts


# ---------------------------------------------------------------------------
# Tier 2 — Comments (GET /task/{id}/comment, separado de apply_task_snapshot)
# ---------------------------------------------------------------------------

def apply_comments(
    clickup_task_id: str,
    comments: list,
    *,
    source: str = 'bootstrap',
    dry_run: bool = False,
    _supa_fn: Optional[Callable] = None,
) -> dict:
    """Apply lista de comentários de uma task → god_clickup_task_comments.

    Idempotente via UPSERT por clickup_comment_id. Não deleta ausentes:
    comentários no ClickUp não são "removidos do array" — ficam até deletados
    explicitamente. Pra simplicidade Tier 2, só faz UPSERT (não tracking de
    delete remoto). Webhook de comment.delete (E1) vai cobrir isso.
    """
    if source not in _VALID_SOURCES:
        raise ValueError(f"source must be one of {_VALID_SOURCES}, got {source!r}")
    if _supa_fn is None:
        raise RuntimeError("apply_comments called without _supa_fn")

    counters = {'comments': 0}
    if dry_run:
        counters['comments'] = len(comments or [])
        return {'outcome': 'applied', 'counters': counters,
                'clickup_task_id': clickup_task_id}

    for c in (comments or []):
        if not isinstance(c, dict):
            continue
        cid = c.get('id')
        if cid is None:
            continue
        user = c.get('user') or {}
        assignee = c.get('assignee') if isinstance(c.get('assignee'), dict) else None
        assigned_by = c.get('assigned_by') if isinstance(c.get('assigned_by'), dict) else None
        # comment_text pode vir como string ou array de fragments
        text = c.get('comment_text')
        if text is None:
            frags = c.get('comment') or []
            if isinstance(frags, list):
                text = ''.join(f.get('text', '') for f in frags if isinstance(f, dict))
        row = {
            'clickup_comment_id': str(cid),
            'clickup_task_id': clickup_task_id,
            'user_id': str(user.get('id')) if isinstance(user, dict) and user.get('id') else None,
            'comment_text': text,
            'resolved': c.get('resolved'),
            'assignee_user_id': (str(assignee.get('id'))
                                 if assignee and assignee.get('id') else None),
            'assigned_by_user_id': (str(assigned_by.get('id'))
                                    if assigned_by and assigned_by.get('id') else None),
            'reactions': c.get('reactions'),
            'date_ms': _to_int_ms(c.get('date')),
            'raw': c,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                _supa_fn,
                'god_clickup_task_comments?on_conflict=clickup_comment_id',
                row,
            )
            counters['comments'] += 1
        except Exception as e:  # noqa: BLE001
            log.warning('insert task_comment(task=%s, cid=%s) failed: %s',
                        clickup_task_id, cid, e)
    return {'outcome': 'applied', 'counters': counters,
            'clickup_task_id': clickup_task_id}


# ---------------------------------------------------------------------------
# Tier 2 — Time entries (GET /team/{id}/time_entries, batched)
# ---------------------------------------------------------------------------

def apply_time_entries(
    entries: list,
    *,
    source: str = 'bootstrap',
    dry_run: bool = False,
    _supa_fn: Optional[Callable] = None,
) -> dict:
    """Apply array de time entries → god_clickup_task_time_entries.

    Cada entry vem com `.task.id` (ClickUp embeds the task) — usamos isso pra
    FK. Entries sem task_id são puladas (não existe coluna "team-level entry"
    no mirror — só task-level).
    """
    if source not in _VALID_SOURCES:
        raise ValueError(f"source must be one of {_VALID_SOURCES}, got {source!r}")
    if _supa_fn is None:
        raise RuntimeError("apply_time_entries called without _supa_fn")

    counters = {'time_entries': 0, 'skipped_no_task': 0}
    if dry_run:
        counters['time_entries'] = len(entries or [])
        return {'outcome': 'applied', 'counters': counters}

    for e in (entries or []):
        if not isinstance(e, dict):
            continue
        eid = e.get('id')
        if eid is None:
            continue
        task_obj = e.get('task') if isinstance(e.get('task'), dict) else {}
        task_id = task_obj.get('id') if isinstance(task_obj, dict) else None
        if not task_id:
            counters['skipped_no_task'] += 1
            continue
        user = e.get('user') if isinstance(e.get('user'), dict) else {}
        row = {
            'clickup_time_entry_id': str(eid),
            'clickup_task_id': str(task_id),
            'user_id': str(user.get('id')) if isinstance(user, dict) and user.get('id') else None,
            'billable': e.get('billable'),
            'start_ms': _to_int_ms(e.get('start')),
            'end_ms': _to_int_ms(e.get('end')),
            'duration_ms': _to_int_ms(e.get('duration')),
            'description': e.get('description'),
            'source': e.get('source'),
            'at_ms': _to_int_ms(e.get('at')),
            'tags': e.get('tags'),
            'raw': e,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                _supa_fn,
                'god_clickup_task_time_entries?on_conflict=clickup_time_entry_id',
                row,
            )
            counters['time_entries'] += 1
        except Exception as ex:  # noqa: BLE001
            log.warning('insert time_entry(eid=%s, task=%s) failed: %s',
                        eid, task_id, ex)
    return {'outcome': 'applied', 'counters': counters}


# ---------------------------------------------------------------------------
# Tier 2 — Views (god_clickup_views), populada em fase do bootstrap
# ---------------------------------------------------------------------------

def apply_views(
    views: list,
    *,
    parent_type: str,
    parent_id: str,
    dry_run: bool = False,
    _supa_fn: Optional[Callable] = None,
) -> int:
    """UPSERT array de views de um parent (space/folder/list) → god_clickup_views.

    `parent_type` decide qual FK preencher. ClickUp manda parent vazio em
    alguns casos (views workspace-level); aceitamos isso e preenchemos só o
    parent que foi informado.
    """
    if _supa_fn is None:
        raise RuntimeError("apply_views called without _supa_fn")
    if parent_type not in ('space', 'folder', 'list', 'everything', 'workspace'):
        raise ValueError(
            f"parent_type must be space|folder|list|everything|workspace, got {parent_type!r}"
        )
    if dry_run:
        return len(views or [])

    count = 0
    for v in (views or []):
        if not isinstance(v, dict):
            continue
        vid = v.get('id')
        if not vid:
            continue
        creator = v.get('creator')
        if isinstance(creator, dict):
            creator_user_id = str(creator.get('id')) if creator.get('id') else None
        elif creator is not None:
            creator_user_id = str(creator)
        else:
            creator_user_id = None
        row = {
            'clickup_view_id': str(vid),
            'name': v.get('name'),
            'type': v.get('type'),
            'parent_type': parent_type,
            'clickup_space_id': str(parent_id) if parent_type == 'space' else None,
            'clickup_folder_id': str(parent_id) if parent_type == 'folder' else None,
            'clickup_list_id': str(parent_id) if parent_type == 'list' else None,
            'creator_user_id': creator_user_id,
            'protected': v.get('protected'),
            'orderindex': v.get('orderindex'),
            'visibility': v.get('visibility'),
            'raw': v,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                _supa_fn,
                'god_clickup_views?on_conflict=clickup_view_id',
                row,
            )
            count += 1
        except Exception as e:  # noqa: BLE001
            log.warning('insert view(id=%s, parent=%s/%s) failed: %s',
                        vid, parent_type, parent_id, e)
    return count


# ---------------------------------------------------------------------------
# Tier 3 — Dependencies (inline em task.dependencies[])
# ---------------------------------------------------------------------------

def _sync_dependencies(
    clickup_task_id: str,
    payload_deps: list,
    *,
    supa_fn: Callable,
    dry_run: bool,
) -> int:
    """Sync inline task.dependencies[] → god_clickup_task_dependencies.

    Strategy: DELETE+INSERT por task (estado completo do payload).
    """
    if dry_run:
        return len(payload_deps or [])

    try:
        supa_fn(
            'DELETE',
            f"god_clickup_task_dependencies?clickup_task_id=eq.{clickup_task_id}",
        )
    except Exception as e:  # noqa: BLE001
        log.warning('delete task_dependencies(task=%s) failed (ignored): %s',
                    clickup_task_id, e)
        return 0

    count = 0
    for d in (payload_deps or []):
        if not isinstance(d, dict):
            continue
        depends_on = d.get('depends_on')
        # Tipo CheckConstraint: aceita só 0 ou 1
        dep_type = _to_int(d.get('type'))
        if not depends_on or dep_type not in (0, 1):
            continue
        row = {
            'clickup_task_id': clickup_task_id,
            'depends_on_task_id': str(depends_on),
            'dependency_type': dep_type,
            'user_id': str(d.get('userid')) if d.get('userid') else None,
            'workspace_id': str(d.get('workspace_id')) if d.get('workspace_id') else None,
            'date_created_ms': _to_int_ms(d.get('date_created')),
            'raw': d,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                supa_fn,
                'god_clickup_task_dependencies?on_conflict=clickup_task_id,depends_on_task_id,dependency_type',
                row,
            )
            count += 1
        except Exception as e:  # noqa: BLE001
            log.warning('insert task_dependency(task=%s, on=%s, type=%s) failed: %s',
                        clickup_task_id, depends_on, dep_type, e)
    return count


# ---------------------------------------------------------------------------
# Tier 3 — Linked tasks (inline em task.linked_tasks[])
# ---------------------------------------------------------------------------

def _sync_linked_tasks(
    clickup_task_id: str,
    payload_links: list,
    *,
    supa_fn: Callable,
    dry_run: bool,
) -> int:
    """Sync inline task.linked_tasks[] → god_clickup_task_linked_tasks.

    ClickUp manda `task_id` no item como o OUTRO lado do link (não o self).
    Mapeamos pra `linked_to_task_id` pra evitar confusão.
    """
    if dry_run:
        return len(payload_links or [])

    try:
        supa_fn(
            'DELETE',
            f"god_clickup_task_linked_tasks?clickup_task_id=eq.{clickup_task_id}",
        )
    except Exception as e:  # noqa: BLE001
        log.warning('delete task_linked_tasks(task=%s) failed (ignored): %s',
                    clickup_task_id, e)
        return 0

    count = 0
    for link in (payload_links or []):
        if not isinstance(link, dict):
            continue
        other = link.get('task_id')
        if not other:
            continue
        row = {
            'clickup_task_id': clickup_task_id,
            'linked_to_task_id': str(other),
            'link_id': str(link.get('link_id')) if link.get('link_id') else None,
            'user_id': str(link.get('userid')) if link.get('userid') else None,
            'workspace_id': str(link.get('workspace_id')) if link.get('workspace_id') else None,
            'date_created_ms': _to_int_ms(link.get('date_created')),
            'raw': link,
            'mirrored_at': _now_iso(),
        }
        try:
            _supa_upsert(
                supa_fn,
                'god_clickup_task_linked_tasks?on_conflict=clickup_task_id,linked_to_task_id',
                row,
            )
            count += 1
        except Exception as e:  # noqa: BLE001
            log.warning('insert task_linked(task=%s, to=%s) failed: %s',
                        clickup_task_id, other, e)
    return count


# ---------------------------------------------------------------------------
# Tier 3 — Sharing (single row per task, object em task.sharing)
# ---------------------------------------------------------------------------

def _sync_sharing(
    clickup_task_id: str,
    payload_sharing: Any,
    *,
    supa_fn: Callable,
    dry_run: bool,
) -> int:
    """Sync task.sharing (object) → god_clickup_task_sharing (1 row per task).

    Se `payload_sharing` for None/missing, NÃO escreve nem deleta — preserva
    estado anterior. Pra "limpar" sharing, ClickUp manda explicitamente
    `{public: false, ...}` no payload (que sobrescreve via UPSERT).
    """
    if dry_run:
        return 1 if isinstance(payload_sharing, dict) else 0
    if not isinstance(payload_sharing, dict):
        return 0

    public_fields = payload_sharing.get('public_fields')
    row = {
        'clickup_task_id': clickup_task_id,
        'public': payload_sharing.get('public'),
        'public_share_expires_on_ms': _to_int_ms(
            payload_sharing.get('public_share_expires_on')
        ),
        'public_fields': public_fields if isinstance(public_fields, list) else None,
        'token': payload_sharing.get('token'),
        'seo_optimized': payload_sharing.get('seo_optimized'),
        'raw': payload_sharing,
        'mirrored_at': _now_iso(),
    }
    try:
        _supa_upsert(
            supa_fn,
            'god_clickup_task_sharing?on_conflict=clickup_task_id',
            row,
        )
        return 1
    except Exception as e:  # noqa: BLE001
        log.warning('upsert task_sharing(task=%s) failed: %s',
                    clickup_task_id, e)
        return 0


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
                      'group_assignees': 0, 'tags': 0,
                      'attachments': 0, 'checklists': 0, 'checklist_items': 0,
                      'dependencies': 0, 'linked_tasks': 0, 'sharing_synced': 0}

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

    # 4. Tier 2 — Sync attachments (inline em task.attachments[])
    counters['attachments'] = _sync_attachments(
        clickup_task_id,
        t.get('attachments') or [],
        supa_fn=_supa_fn,
        dry_run=dry_run,
    )

    # 5. Tier 2 — Sync checklists + items (inline em task.checklists[])
    cl_counts = _sync_checklists(
        clickup_task_id,
        t.get('checklists') or [],
        supa_fn=_supa_fn,
        dry_run=dry_run,
    )
    counters['checklists'] = cl_counts.get('checklists', 0)
    counters['checklist_items'] = cl_counts.get('checklist_items', 0)

    # 6. Tier 3 — Sync dependencies (inline em task.dependencies[])
    counters['dependencies'] = _sync_dependencies(
        clickup_task_id,
        t.get('dependencies') or [],
        supa_fn=_supa_fn,
        dry_run=dry_run,
    )

    # 7. Tier 3 — Sync linked_tasks (inline em task.linked_tasks[])
    counters['linked_tasks'] = _sync_linked_tasks(
        clickup_task_id,
        t.get('linked_tasks') or [],
        supa_fn=_supa_fn,
        dry_run=dry_run,
    )

    # 8. Tier 3 — Sync sharing (single row em task.sharing)
    counters['sharing_synced'] = _sync_sharing(
        clickup_task_id,
        t.get('sharing'),
        supa_fn=_supa_fn,
        dry_run=dry_run,
    )

    # 9. Activity log (idempotente via event_id; bootstrap não polui muito)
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
