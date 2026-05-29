"""
clickup_bootstrap — Async bootstrap runner para o ClickUp → Spalla Mirror (Tier 1).

Refatorado 2026-05-29: schema 1:1 ClickUp, tabelas god_clickup_*. Tier 1 = MVP
(members, spaces, statuses, custom_items, folders, lists, tasks, assignees, tags).
Tier 2 (comments, attachments, time_entries, checklists, views) virá depois.

Public surface:
    run_bootstrap(team_id, dry_run, scope, job_id, _supa_fn, _clickup=None)

Phases run sequentially in the caller's thread (HTTP layer spawns via
threading.Thread(daemon=False)). Each phase wrapped em try/except via _run_phase —
falha de uma fase NÃO aborta o bootstrap, só registra em metadata.errors[] e
god_task_activity_log.

Stdlib only. Sem requests/httpx — _supa_fn injetado.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


PHASES = (
    'members',
    'custom_items',
    'spaces',
    'statuses',
    'structure',          # folders + lists (folderless + in-folder)
    'views',              # Tier 2 — views per space/folder/list
    'tasks',              # inclui attachments + checklists inline (Tier 2)
    'comments',           # Tier 2 — per task
    'time_entries',       # Tier 2 — per task
)

_VALID_SCOPES = frozenset({'full', 'structure_only'})


# ---------------------------------------------------------------------------
# Lazy client resolver
# ---------------------------------------------------------------------------

def _resolve_clickup(_clickup):
    if _clickup is not None:
        return _clickup
    from clickup_client import get_client  # type: ignore
    return get_client()


# ---------------------------------------------------------------------------
# Sync-state upsert (god_clickup_sync_state, scope='bootstrap')
# Mantida igual a antes — tabela está OK (smoke probe valida).
# ---------------------------------------------------------------------------

def _upsert_sync_state(
    *,
    job_id: str,
    team_id: str,
    dry_run: bool,
    scope: str,
    current_phase: str,
    counters: dict,
    outcome: Optional[str] = None,
    last_error: Optional[str] = None,
    warnings_list: Optional[list] = None,
    errors_list: Optional[list] = None,
    _supa_fn: Callable,
) -> None:
    metadata = {
        'team_id': team_id,
        'dry_run': dry_run,
        'scope': scope,
        'current_phase': current_phase,
        'counters': counters,
        'outcome': outcome or 'running',
        'warnings': list(warnings_list or []),
        'errors': list(errors_list or []),
    }
    row = {
        'scope': 'bootstrap',
        'scope_id': job_id,
        'last_run_at': datetime.now(timezone.utc).isoformat(),
        'last_error': last_error,
        'metadata': metadata,
    }
    try:
        _supa_fn(
            'POST',
            'god_clickup_sync_state?on_conflict=scope,scope_id',
            row,
            extra_prefer='resolution=merge-duplicates',
        )
    except TypeError:
        try:
            _supa_fn(
                'POST',
                'god_clickup_sync_state?on_conflict=scope,scope_id',
                row,
            )
        except Exception as e:  # noqa: BLE001
            log.warning('sync_state upsert failed (ignored): %s', e)
    except Exception as e:  # noqa: BLE001
        log.warning('sync_state upsert failed (ignored): %s', e)


# ---------------------------------------------------------------------------
# Helper: POST com fallback de signature pra _supa_fn que não aceita extra_prefer
# ---------------------------------------------------------------------------

def _supa_upsert(_supa_fn: Callable, path: str, row: dict) -> Any:
    """POST com on_conflict + Prefer: resolution=merge-duplicates.

    Fallback de TypeError pra suportar test stubs com signature antiga.
    Em UPSERT real-prod, on_conflict é responsabilidade do caller (já vem no path).
    """
    try:
        return _supa_fn(
            'POST', path, row,
            extra_prefer='resolution=merge-duplicates',
        )
    except TypeError:
        return _supa_fn('POST', path, row)


# ---------------------------------------------------------------------------
# Upsert helpers — UMA função por tabela. Schema 1:1 ClickUp.
# Cada função recebe `dry_run` e retorna count de rows escritas.
# ---------------------------------------------------------------------------

def _upsert_members(members, dry_run: bool, _supa_fn: Callable) -> int:
    """Upsert workspace members em god_clickup_members.

    Input vem de /team/{id} → team.members[].user. Cada elemento pode ser
    {user: {...}, invited_by: {...}, can_edit_tags: bool, ...} ou só user dict.
    """
    if not members:
        return 0
    if dry_run:
        return len(members)
    count = 0
    for m in members:
        user = (m.get('user') or m) if isinstance(m, dict) else {}
        if not user.get('id'):
            continue
        row = {
            'clickup_user_id': str(user['id']),
            'username': user.get('username'),
            'email': user.get('email'),
            'color': user.get('color'),
            'profile_picture': user.get('profilePicture'),
            'initials': user.get('initials'),
            'role': user.get('role'),
            'role_key': user.get('role_key'),
            'role_subtype': user.get('role_subtype'),
            'custom_role_id': (user.get('custom_role') or {}).get('id') if isinstance(user.get('custom_role'), dict) else None,
            'last_active_ms': _to_int_ms(user.get('last_active')),
            'date_joined_ms': _to_int_ms(user.get('date_joined')),
            'date_invited_ms': _to_int_ms(user.get('date_invited')),
            'raw': user,
            'mirrored_at': _now_iso(),
        }
        _supa_upsert(_supa_fn, 'god_clickup_members?on_conflict=clickup_user_id', row)
        count += 1
    return count


def _upsert_custom_items(items, dry_run: bool, _supa_fn: Callable) -> int:
    """Upsert task type catalog em god_clickup_custom_items.

    Input vem de /team/{id}/custom_item — array com id/name/description/avatar.
    """
    if not items:
        return 0
    if dry_run:
        return len(items)
    count = 0
    for it in items:
        if it.get('id') is None:
            continue
        row = {
            'clickup_custom_item_id': int(it['id']),
            'name': it.get('name') or '',
            'description': it.get('description'),
            'avatar': it.get('avatar'),
            'raw': it,
            'mirrored_at': _now_iso(),
        }
        _supa_upsert(_supa_fn, 'god_clickup_custom_items?on_conflict=clickup_custom_item_id', row)
        count += 1
    return count


def _upsert_spaces(spaces, dry_run: bool, _supa_fn: Callable) -> int:
    """Upsert spaces em god_clickup_spaces.

    `features` jsonb preserva flags (sprints/time_tracking/points/custom_items).
    """
    if not spaces:
        return 0
    if dry_run:
        return len(spaces)
    count = 0
    for s in spaces:
        if not s.get('id'):
            continue
        row = {
            'clickup_space_id': str(s['id']),
            'name': s.get('name'),
            'color': s.get('color'),
            'avatar': s.get('avatar'),
            'private': s.get('private'),
            'archived': s.get('archived'),
            'multiple_assignees': s.get('multiple_assignees'),
            'admin_can_manage': s.get('admin_can_manage'),
            'features': s.get('features'),
            'raw': s,
            'mirrored_at': _now_iso(),
        }
        _supa_upsert(_supa_fn, 'god_clickup_spaces?on_conflict=clickup_space_id', row)
        count += 1
    return count


def _upsert_statuses(space, dry_run: bool, _supa_fn: Callable) -> int:
    """Upsert statuses do space em god_clickup_statuses.

    Statuses estão inline em `space.statuses[]` (id/status/type/orderindex/color).
    PK composta (space_id, status_id) → mesmo space pode ter múltiplos status IDs.
    """
    if not space:
        return 0
    space_id = str(space.get('id') or '')
    if not space_id:
        return 0
    statuses = space.get('statuses') or []
    if not statuses:
        return 0
    if dry_run:
        return len(statuses)
    count = 0
    for st in statuses:
        if not st.get('id'):
            continue
        row = {
            'clickup_status_id': str(st['id']),
            'clickup_space_id': space_id,
            'status': st.get('status') or '',
            'type': st.get('type'),
            'color': st.get('color'),
            'orderindex': st.get('orderindex'),
            'raw': st,
            'mirrored_at': _now_iso(),
        }
        _supa_upsert(
            _supa_fn,
            'god_clickup_statuses?on_conflict=clickup_space_id,clickup_status_id',
            row,
        )
        count += 1
    return count


def _upsert_folders(folders, space_id: str, dry_run: bool, _supa_fn: Callable) -> int:
    """Upsert folders em god_clickup_folders."""
    if not folders:
        return 0
    if dry_run:
        return len(folders)
    count = 0
    for f in folders:
        if not f.get('id'):
            continue
        row = {
            'clickup_folder_id': str(f['id']),
            'clickup_space_id': str(space_id),
            'name': f.get('name') or '',
            'orderindex': f.get('orderindex'),
            'override_statuses': f.get('override_statuses'),
            'hidden': f.get('hidden'),
            'archived': f.get('archived'),
            'task_count': _to_int(f.get('task_count')),
            'raw': f,
            'mirrored_at': _now_iso(),
        }
        _supa_upsert(_supa_fn, 'god_clickup_folders?on_conflict=clickup_folder_id', row)
        count += 1
    return count


def _upsert_lists(lists, space_id: str, folder_id: Optional[str],
                  dry_run: bool, _supa_fn: Callable) -> int:
    """Upsert lists em god_clickup_lists. folder_id=None → folderless."""
    if not lists:
        return 0
    if dry_run:
        return len(lists)
    count = 0
    for lst in lists:
        if not lst.get('id'):
            continue
        assignee = lst.get('assignee') or {}
        row = {
            'clickup_list_id': str(lst['id']),
            'clickup_space_id': str(space_id),
            'clickup_folder_id': str(folder_id) if folder_id else None,
            'name': lst.get('name') or '',
            'content': lst.get('content'),
            'orderindex': lst.get('orderindex'),
            'archived': lst.get('archived'),
            'override_statuses': lst.get('override_statuses'),
            'task_count': _to_int(lst.get('task_count')),
            'due_date_ms': _to_int_ms(lst.get('due_date')),
            'start_date_ms': _to_int_ms(lst.get('start_date')),
            'assignee_user_id': str(assignee.get('id')) if assignee.get('id') else None,
            'raw': lst,
            'mirrored_at': _now_iso(),
        }
        _supa_upsert(_supa_fn, 'god_clickup_lists?on_conflict=clickup_list_id', row)
        count += 1
    return count


# ---------------------------------------------------------------------------
# Type coercion utilities (ClickUp manda muita coisa como string)
# ---------------------------------------------------------------------------

def _to_int(v):
    """Coerce v pra int (None se inválido)."""
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _to_int_ms(v):
    """Coerce timestamp ms (ClickUp manda como string). None se inválido."""
    return _to_int(v)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Phase wrapper (mantido idêntico ao código pré-refactor)
# ---------------------------------------------------------------------------

def _run_phase(
    phase_name: str,
    body: Callable[[], int],
    *,
    job_id: str,
    team_id: str,
    dry_run: bool,
    scope: str,
    counters: dict,
    metadata_errors: list,
    metadata_warnings: list,
    _supa_fn: Callable,
) -> Optional[int]:
    """Execute one phase. On exception, log + record + continue (AC8)."""
    _upsert_sync_state(
        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
        current_phase=phase_name, counters=counters,
        outcome='running',
        warnings_list=metadata_warnings,
        errors_list=metadata_errors,
        _supa_fn=_supa_fn,
    )
    try:
        result = body()
        _upsert_sync_state(
            job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
            current_phase=phase_name, counters=counters,
            outcome='running',
            warnings_list=metadata_warnings,
            errors_list=metadata_errors,
            _supa_fn=_supa_fn,
        )
        return result
    except Exception as e:  # noqa: BLE001
        err_msg = f"{type(e).__name__}: {e}"
        log.exception('bootstrap phase=%s failed: %s', phase_name, err_msg)
        counters['errors'] = counters.get('errors', 0) + 1
        partial = counters.get(phase_name, 0)
        metadata_errors.append({
            'phase': phase_name,
            'error_msg': err_msg,
            'ts': _now_iso(),
            'partial_count': partial,
        })
        if not dry_run:
            try:
                event_id = f"bootstrap:{job_id}:{phase_name}:{int(time.time()*1000)}"
                _supa_fn('POST', 'god_task_activity_log', {
                    'task_id': None,
                    'clickup_task_id': None,
                    'event_type': 'bootstrap_phase_error',
                    'event_id': event_id,
                    'source': 'bootstrap',
                    'payload': {
                        'phase': phase_name,
                        'error_msg': err_msg,
                        'partial_count': partial,
                        'job_id': job_id,
                    },
                    'outcome': 'error',
                    'error': err_msg,
                })
            except Exception as log_err:  # noqa: BLE001
                log.warning('activity_log insert for phase=%s failed (ignored): %s',
                            phase_name, log_err)
        _upsert_sync_state(
            job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
            current_phase=phase_name, counters=counters,
            outcome='running',
            last_error=err_msg,
            warnings_list=metadata_warnings,
            errors_list=metadata_errors,
            _supa_fn=_supa_fn,
        )
        return None


# ---------------------------------------------------------------------------
# Smoke probe (E0.S10) — escreve em god_clickup_sync_state com scope='bootstrap'
# e scope_id prefixado 'probe:' pra distinguir.
# ---------------------------------------------------------------------------

def _smoke_probe_write_read(supa_fn: Callable, job_id: str) -> None:
    """Probe write+read end-to-end ANTES de processar workspace.

    scope='bootstrap' respeita CHECK constraint; scope_id='probe:<job8>:<ts>'
    fica em ≤50 chars (VARCHAR(50)) e zero colisão com bootstrap real (que
    usa scope_id=<job_uuid> puro).
    """
    probe_scope_id = f"probe:{job_id[:8]}:{int(time.time())}"
    assert len(probe_scope_id) <= 50, (
        f"probe_scope_id too long: {len(probe_scope_id)} > 50 — "
        f"would violate VARCHAR(50) on god_clickup_sync_state.scope_id"
    )
    probe_body = {
        'scope': 'bootstrap',
        'scope_id': probe_scope_id,
        'last_synced_at_ms': 0,
        'metadata': {'kind': 'smoke_probe', 'created_for_job': job_id},
    }
    try:
        resp = supa_fn('POST', 'god_clickup_sync_state', probe_body)
        status = getattr(resp, 'status_code', None)
        if status is not None and status not in (200, 201):
            raise RuntimeError(
                f"smoke probe INSERT failed: HTTP {status} — possible RLS block "
                f"or auth issue. resp={resp!r}"
            )
        if isinstance(resp, list) and not resp:
            raise RuntimeError(
                "smoke probe INSERT returned empty list — RLS silent block"
            )
        check = supa_fn(
            'GET',
            f"god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.{probe_scope_id}",
        )
        if not check or (isinstance(check, list) and not check):
            raise RuntimeError(
                "smoke probe SELECT returned empty — write claimed success but "
                "row not persisted"
            )
    finally:
        try:
            supa_fn(
                'DELETE',
                f"god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.{probe_scope_id}",
            )
        except Exception as cleanup_err:  # noqa: BLE001
            log.warning('smoke probe cleanup failed (non-fatal): %s', cleanup_err)
    log.info('smoke probe OK: write+read functional')


# ---------------------------------------------------------------------------
# Main bootstrap runner
# ---------------------------------------------------------------------------

def run_bootstrap(
    team_id: str,
    dry_run: bool,
    scope: str,
    job_id: str,
    _supa_fn: Callable,
    _clickup: Optional[Any] = None,
    resume: bool = False,
) -> dict:
    """Full Tier 1 bootstrap.

    scope='structure_only' → para após `structure` (não baixa tasks).
    scope='full' → tudo até `tasks`.

    resume=True → lê sync_state existente pra esse job_id, restaura counters
    (lists_processed, tasks) e pula as primeiras N lists em `_phase_tasks`.
    Usado pra retomar bootstrap orfão (Railway cycling / SIGTERM mid-loop) —
    E0.S11.

    Returns counters + outcome ∈ {finished, finished_with_errors, error, stuck}.
    """
    if scope not in _VALID_SCOPES:
        raise ValueError(f"scope must be one of {_VALID_SCOPES}, got {scope!r}")

    counters: dict = {}
    metadata_errors: list = []
    metadata_warnings: list = []

    # E0.S11 — resume: pré-carrega counters do sync_state pra esse job_id.
    if resume and not dry_run:
        try:
            prior = _supa_fn(
                'GET',
                f"god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.{job_id}&select=metadata",
            )
            rows = prior if isinstance(prior, list) else (
                prior.json() if hasattr(prior, 'json') else []
            )
            if rows:
                prior_meta = rows[0].get('metadata') or {}
                prior_counters = prior_meta.get('counters') or {}
                if isinstance(prior_counters, dict):
                    counters.update(prior_counters)
                prior_warnings = prior_meta.get('warnings') or []
                prior_errors = prior_meta.get('errors') or []
                if isinstance(prior_warnings, list):
                    metadata_warnings.extend(prior_warnings)
                if isinstance(prior_errors, list):
                    metadata_errors.extend(prior_errors)
                log.info('resume: restored counters=%s from job_id=%s',
                         counters, job_id)
                metadata_warnings.append({
                    'kind': 'resume',
                    'msg': f"retomando job_id={job_id} de lists_processed="
                           f"{counters.get('lists_processed', 0)}",
                    'ts': _now_iso(),
                })
            else:
                log.warning('resume requested but no prior sync_state found for '
                            'job_id=%s — starting from scratch', job_id)
        except Exception as e:  # noqa: BLE001
            log.warning('resume failed to load prior sync_state (ignored): %s', e)

    _upsert_sync_state(
        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
        current_phase=('resuming' if resume else 'starting'), counters=counters,
        outcome='running',
        warnings_list=metadata_warnings,
        errors_list=metadata_errors,
        _supa_fn=_supa_fn,
    )

    # Best-effort PostgREST reload.
    try:
        _supa_fn('POST', 'rpc/exec_sql', {'sql': "NOTIFY pgrst, 'reload schema';"})
    except Exception as e:  # noqa: BLE001
        metadata_warnings.append({
            'kind': 'reload_skipped',
            'msg': f"rpc/exec_sql not available — rodar NOTIFY manualmente ({type(e).__name__})",
            'ts': _now_iso(),
        })

    # Smoke probe.
    if not dry_run:
        try:
            _smoke_probe_write_read(_supa_fn, job_id)
        except RuntimeError as probe_err:
            err_msg = f"{type(probe_err).__name__}: {probe_err}"
            log.error('bootstrap SMOKE PROBE failed: %s', err_msg)
            metadata_errors.append({
                'phase': 'smoke_probe',
                'error_msg': err_msg,
                'ts': _now_iso(),
                'partial_count': 0,
            })
            _upsert_sync_state(
                job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
                current_phase='smoke_probe', counters=counters,
                outcome='error', last_error=err_msg,
                warnings_list=metadata_warnings,
                errors_list=metadata_errors,
                _supa_fn=_supa_fn,
            )
            return {'job_id': job_id, 'outcome': 'error', 'counters': counters,
                    'errors': metadata_errors, 'warnings': metadata_warnings}

    # Resolve ClickUp client.
    try:
        clickup = _resolve_clickup(_clickup)
    except Exception as e:  # noqa: BLE001
        err_msg = f"{type(e).__name__}: {e}"
        log.exception('bootstrap could not resolve ClickUp client: %s', err_msg)
        metadata_errors.append({
            'phase': 'boot', 'error_msg': err_msg,
            'ts': _now_iso(), 'partial_count': 0,
        })
        _upsert_sync_state(
            job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
            current_phase='boot', counters=counters,
            outcome='error', last_error=err_msg,
            warnings_list=metadata_warnings,
            errors_list=metadata_errors,
            _supa_fn=_supa_fn,
        )
        return {'job_id': job_id, 'outcome': 'error', 'counters': counters,
                'errors': metadata_errors, 'warnings': metadata_warnings}

    # =================================================================
    # PHASE 1 — members
    # =================================================================
    def _phase_members():
        team = clickup.get_team(team_id) or {}
        members = team.get('members') or []
        counters['members'] = _upsert_members(members, dry_run, _supa_fn)
        return counters['members']

    _run_phase('members', _phase_members, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # PHASE 2 — custom_items (task types do workspace)
    # =================================================================
    def _phase_custom_items():
        items = []
        try:
            items = clickup.list_custom_items(team_id) or []
        except Exception as e:  # noqa: BLE001
            # Workspace pode não ter custom_items endpoint disponível — não fatal.
            log.warning('list_custom_items failed (using empty list): %s', e)
        counters['custom_items'] = _upsert_custom_items(items, dry_run, _supa_fn)
        return counters['custom_items']

    _run_phase('custom_items', _phase_custom_items, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # PHASE 3 — spaces
    # =================================================================
    spaces: list = []

    def _phase_spaces():
        nonlocal spaces
        spaces = clickup.list_spaces(team_id) or []
        counters['spaces'] = _upsert_spaces(spaces, dry_run, _supa_fn)
        return counters['spaces']

    _run_phase('spaces', _phase_spaces, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # PHASE 4 — statuses (1 chamada por space, statuses vêm inline)
    # =================================================================
    def _phase_statuses():
        st_count = 0
        for s in spaces:
            st_count += _upsert_statuses(s, dry_run, _supa_fn)
        counters['statuses'] = st_count
        return st_count

    _run_phase('statuses', _phase_statuses, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # PHASE 5 — structure (folders + lists)
    # =================================================================
    all_folders: list = []
    all_lists: list = []  # [(list_dict, space_id, folder_id_or_None)]

    def _phase_structure():
        nonlocal all_folders, all_lists
        f_count = 0
        l_count = 0
        for space in spaces:
            sid = str(space['id'])
            folders = clickup.list_folders(sid) or []
            f_count += _upsert_folders(folders, sid, dry_run, _supa_fn)
            for f in folders:
                all_folders.append((f, sid))

            folderless = clickup.list_folderless_lists(sid) or []
            l_count += _upsert_lists(folderless, sid, None, dry_run, _supa_fn)
            for lst in folderless:
                all_lists.append((lst, sid, None))

            for f in folders:
                fid = str(f['id'])
                in_folder = clickup.list_lists(fid) or []
                l_count += _upsert_lists(in_folder, sid, fid, dry_run, _supa_fn)
                for lst in in_folder:
                    all_lists.append((lst, sid, fid))
        counters['folders'] = f_count
        counters['lists'] = l_count
        return f_count + l_count

    _run_phase('structure', _phase_structure, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # SCOPE GATE — structure_only stops here
    # =================================================================
    if scope == 'structure_only':
        outcome = 'finished' if counters.get('errors', 0) == 0 else 'finished_with_errors'
        _upsert_sync_state(
            job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
            current_phase='finished', counters=counters,
            outcome=outcome,
            warnings_list=metadata_warnings,
            errors_list=metadata_errors,
            _supa_fn=_supa_fn,
        )
        return {'job_id': job_id, 'outcome': outcome, 'counters': counters,
                'errors': metadata_errors, 'warnings': metadata_warnings}

    # =================================================================
    # PHASE 6 (Tier 2) — views (per space/folder/list)
    # =================================================================
    def _phase_views():
        try:
            from clickup_apply import apply_views  # type: ignore
        except Exception as ie:  # noqa: BLE001
            raise RuntimeError(f"clickup_apply.apply_views unavailable: {ie}")

        # Coletar parents (space/folder/list) em ordem determinística
        parents: list = []  # list of (parent_type, parent_id)
        for s in sorted(spaces, key=lambda x: str(x.get('id', ''))):
            parents.append(('space', str(s['id'])))
        for f, sid in sorted(all_folders, key=lambda tup: str(tup[0].get('id', ''))):
            parents.append(('folder', str(f['id'])))
        for lst, _sid, _fid in sorted(all_lists, key=lambda tup: str(tup[0].get('id', ''))):
            parents.append(('list', str(lst['id'])))

        v_count = int(counters.get('views', 0) or 0)
        done = int(counters.get('views_parents_processed', 0) or 0)
        total = len(parents)
        # Baseline ANTES do loop (mesmo padrão E0.S11)
        counters['views'] = v_count
        counters['views_parents_processed'] = done
        counters['views_parents_total'] = total
        skip_n = done if (resume and done > 0) else 0
        if skip_n >= total and total > 0:
            log.info('resume: views_parents_processed=%s already covers total=%s — '
                     'views phase no-op', skip_n, total)
            return v_count
        if skip_n > 0:
            log.info('resume: skipping first %s/%s view parents', skip_n, total)

        for parent_type, parent_id in parents[skip_n:]:
            try:
                views = clickup.list_views(parent_type, parent_id) or []
            except Exception as ve:  # noqa: BLE001
                log.warning('list_views(%s=%s) failed: %s',
                            parent_type, parent_id, ve)
                views = []
            try:
                added = apply_views(
                    views, parent_type=parent_type, parent_id=parent_id,
                    dry_run=dry_run, _supa_fn=_supa_fn,
                )
                v_count += added
            except Exception as ae:  # noqa: BLE001
                log.warning('apply_views(%s=%s) failed: %s',
                            parent_type, parent_id, ae)
            done += 1
            counters['views'] = v_count
            counters['views_parents_processed'] = done
            # Checkpoint a cada 20 parents pra não inflar IO de sync_state
            if done % 20 == 0 or done == total:
                try:
                    _upsert_sync_state(
                        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
                        current_phase='views', counters=counters,
                        outcome='running',
                        warnings_list=metadata_warnings,
                        errors_list=metadata_errors,
                        _supa_fn=_supa_fn,
                    )
                except Exception as ckpt_err:  # noqa: BLE001
                    log.warning('views checkpoint failed at %s/%s: %s',
                                done, total, ckpt_err)
        return v_count

    _run_phase('views', _phase_views, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # PHASE 7 — tasks (paginated, batch=100, via apply_task_snapshot)
    # =================================================================
    def _phase_tasks():
        try:
            from clickup_apply import apply_task_snapshot  # type: ignore
        except Exception as ie:  # noqa: BLE001
            raise RuntimeError(f"clickup_apply unavailable: {ie}")

        # E0.S11 — ordem determinística por clickup_list_id pra resume safe.
        # Sem isso, ordem do `all_lists` depende de ClickUp paginar spaces/folders
        # na mesma sequência entre invocações (frágil).
        all_lists.sort(key=lambda tup: str(tup[0].get('id', '')))

        t_count = int(counters.get('tasks', 0) or 0)
        lists_done = int(counters.get('lists_processed', 0) or 0)
        total_lists = len(all_lists)
        # Set baseline counters BEFORE loop, so stuck detection works even if
        # _phase_tasks raises before any list completes (E0.S11).
        counters['tasks'] = t_count
        counters['lists_processed'] = lists_done
        counters['lists_total'] = total_lists
        skip_n = lists_done if (resume and lists_done > 0) else 0
        if skip_n >= total_lists and total_lists > 0:
            log.info('resume: lists_processed=%s already covers total=%s — '
                     'tasks phase no-op', skip_n, total_lists)
            return t_count
        if skip_n > 0:
            log.info('resume: skipping first %s/%s lists', skip_n, total_lists)
        _clickup_lambda = lambda: clickup  # noqa: E731

        for lst, _sid, _fid in all_lists[skip_n:]:
            lid = str(lst['id'])
            page = 0
            while True:
                try:
                    tasks = clickup.list_tasks(
                        lid, page=page, include_closed=True, subtasks=True,
                    ) or []
                except Exception as ve:  # noqa: BLE001
                    log.warning('list_tasks(list=%s, page=%s) failed: %s',
                                lid, page, ve)
                    break
                if not tasks:
                    break
                for t in tasks:
                    try:
                        apply_task_snapshot(
                            t,
                            source='bootstrap',
                            dry_run=dry_run,
                            _supa_fn=_supa_fn,
                            _clickup_fn=_clickup_lambda,
                        )
                        t_count += 1
                    except Exception as te:  # noqa: BLE001
                        log.warning('apply_task_snapshot(task=%s) failed: %s',
                                    (t.get('id') if isinstance(t, dict) else '?'), te)
                page += 1
            # Checkpoint POR LIST (E0.S9 — fix orphan zombie).
            lists_done += 1
            counters['tasks'] = t_count
            counters['lists_processed'] = lists_done
            counters['lists_total'] = total_lists
            try:
                _upsert_sync_state(
                    job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
                    current_phase='tasks', counters=counters,
                    outcome='running',
                    warnings_list=metadata_warnings,
                    errors_list=metadata_errors,
                    _supa_fn=_supa_fn,
                )
            except Exception as ckpt_err:  # noqa: BLE001
                log.warning('checkpoint failed at list %s/%s: %s',
                            lists_done, total_lists, ckpt_err)
        counters['tasks'] = t_count
        counters['lists_processed'] = lists_done
        return t_count

    _run_phase('tasks', _phase_tasks, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # PHASE 8 (Tier 2) — comments (per task, via GET /task/{id}/comment)
    # =================================================================
    def _fetch_mirrored_task_ids() -> list:
        """SELECT clickup_task_id FROM god_clickup_tasks, ordenado pra determinismo."""
        try:
            resp = _supa_fn('GET', 'god_clickup_tasks?select=clickup_task_id')
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"failed to list mirrored task_ids: {e}")
        rows = resp if isinstance(resp, list) else (
            resp.json() if hasattr(resp, 'json') else []
        )
        ids = sorted({r.get('clickup_task_id') for r in rows
                      if isinstance(r, dict) and r.get('clickup_task_id')})
        return ids

    def _phase_comments():
        try:
            from clickup_apply import apply_comments  # type: ignore
        except Exception as ie:  # noqa: BLE001
            raise RuntimeError(f"clickup_apply.apply_comments unavailable: {ie}")

        task_ids = _fetch_mirrored_task_ids()
        c_count = int(counters.get('comments', 0) or 0)
        done = int(counters.get('tasks_with_comments_processed', 0) or 0)
        total = len(task_ids)
        counters['comments'] = c_count
        counters['tasks_with_comments_processed'] = done
        counters['tasks_with_comments_total'] = total
        skip_n = done if (resume and done > 0) else 0
        if skip_n >= total and total > 0:
            log.info('resume: tasks_with_comments_processed=%s already covers '
                     'total=%s — comments phase no-op', skip_n, total)
            return c_count
        if skip_n > 0:
            log.info('resume: skipping first %s/%s tasks for comments',
                     skip_n, total)

        for tid in task_ids[skip_n:]:
            try:
                comments = clickup.list_comments(tid) or []
            except Exception as ve:  # noqa: BLE001
                log.warning('list_comments(task=%s) failed: %s', tid, ve)
                comments = []
            try:
                res = apply_comments(
                    tid, comments,
                    source='bootstrap', dry_run=dry_run, _supa_fn=_supa_fn,
                )
                c_count += res['counters'].get('comments', 0)
            except Exception as ae:  # noqa: BLE001
                log.warning('apply_comments(task=%s) failed: %s', tid, ae)
            done += 1
            counters['comments'] = c_count
            counters['tasks_with_comments_processed'] = done
            if done % 25 == 0 or done == total:
                try:
                    _upsert_sync_state(
                        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
                        current_phase='comments', counters=counters,
                        outcome='running',
                        warnings_list=metadata_warnings,
                        errors_list=metadata_errors,
                        _supa_fn=_supa_fn,
                    )
                except Exception as ckpt_err:  # noqa: BLE001
                    log.warning('comments checkpoint failed at %s/%s: %s',
                                done, total, ckpt_err)
        return c_count

    _run_phase('comments', _phase_comments, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # PHASE 9 (Tier 2) — time_entries (per task, via /team/{id}/time_entries)
    # =================================================================
    def _phase_time_entries():
        try:
            from clickup_apply import apply_time_entries  # type: ignore
        except Exception as ie:  # noqa: BLE001
            raise RuntimeError(f"clickup_apply.apply_time_entries unavailable: {ie}")

        task_ids = _fetch_mirrored_task_ids()
        te_count = int(counters.get('time_entries', 0) or 0)
        done = int(counters.get('tasks_with_time_processed', 0) or 0)
        total = len(task_ids)
        counters['time_entries'] = te_count
        counters['tasks_with_time_processed'] = done
        counters['tasks_with_time_total'] = total
        skip_n = done if (resume and done > 0) else 0
        if skip_n >= total and total > 0:
            log.info('resume: tasks_with_time_processed=%s already covers '
                     'total=%s — time_entries phase no-op', skip_n, total)
            return te_count
        if skip_n > 0:
            log.info('resume: skipping first %s/%s tasks for time_entries',
                     skip_n, total)

        # ClickUp limita /time_entries aos últimos ~30d sem start_date — pra
        # garantir histórico completo, passamos start_date=0 (epoch) e
        # end_date=now+1d. Ainda assim API pode capar; cobrir gaps via E3
        # reconcile cron quando existir.
        epoch_ms_now = int(time.time() * 1000) + 86_400_000  # +1 day buffer
        for tid in task_ids[skip_n:]:
            try:
                entries = clickup.list_time_entries(
                    team_id=team_id, task_id=tid,
                    start_date=0, end_date=epoch_ms_now,
                ) or []
            except Exception as ve:  # noqa: BLE001
                log.warning('list_time_entries(task=%s) failed: %s', tid, ve)
                entries = []
            try:
                res = apply_time_entries(
                    entries,
                    source='bootstrap', dry_run=dry_run, _supa_fn=_supa_fn,
                )
                te_count += res['counters'].get('time_entries', 0)
            except Exception as ae:  # noqa: BLE001
                log.warning('apply_time_entries(task=%s) failed: %s', tid, ae)
            done += 1
            counters['time_entries'] = te_count
            counters['tasks_with_time_processed'] = done
            if done % 25 == 0 or done == total:
                try:
                    _upsert_sync_state(
                        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
                        current_phase='time_entries', counters=counters,
                        outcome='running',
                        warnings_list=metadata_warnings,
                        errors_list=metadata_errors,
                        _supa_fn=_supa_fn,
                    )
                except Exception as ckpt_err:  # noqa: BLE001
                    log.warning('time_entries checkpoint failed at %s/%s: %s',
                                done, total, ckpt_err)
        return te_count

    _run_phase('time_entries', _phase_time_entries, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =================================================================
    # FINAL — outcome resolution
    # =================================================================
    # E0.S11 + Tier 2 — stuck: qualquer fase iterativa terminou mas não cobriu
    # todas as unidades de trabalho. Sinal pra E3 reconcile cron + dashboard
    # saberem que o job morreu mid-loop (Railway cycle/SIGTERM).
    def _incomplete(processed_key: str, total_key: str) -> bool:
        total = int(counters.get(total_key, 0) or 0)
        processed = int(counters.get(processed_key, 0) or 0)
        return total > 0 and processed < total

    any_incomplete = (
        _incomplete('lists_processed', 'lists_total')
        or _incomplete('views_parents_processed', 'views_parents_total')
        or _incomplete('tasks_with_comments_processed', 'tasks_with_comments_total')
        or _incomplete('tasks_with_time_processed', 'tasks_with_time_total')
    )
    if any_incomplete:
        outcome = 'stuck'
    elif counters.get('errors', 0) == 0:
        outcome = 'finished'
    else:
        outcome = 'finished_with_errors'
    _upsert_sync_state(
        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
        current_phase='finished', counters=counters,
        outcome=outcome,
        warnings_list=metadata_warnings,
        errors_list=metadata_errors,
        _supa_fn=_supa_fn,
    )
    return {'job_id': job_id, 'outcome': outcome, 'counters': counters,
            'errors': metadata_errors, 'warnings': metadata_warnings}
