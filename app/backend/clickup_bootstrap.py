"""
clickup_bootstrap — Async bootstrap runner for the ClickUp → Spalla Mirror.

Story: E0.S7 (EPIC-CLICKUP-MIRROR-E0).
SPEC: docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §4 (bootstrap inicial).

Public surface:
    run_bootstrap(team_id, dry_run, scope, job_id, _supa_fn, _clickup=None)

Runs the full bootstrap sequence in the calling thread (the HTTP layer spawns
it via threading.Thread(daemon=False)). Phases are wrapped in try/except so a
single phase failure does not abort the run; errors accumulate in
metadata.errors[] and emit one row in god_task_activity_log per failure.

Reuses E0.S5 ClickUpClient (read-only, token-bucket) and E0.S6
apply_task_snapshot (per-task idempotent core). Stdlib-only.

NOTE (AC11): this module DOES NOT register or delete any ClickUp webhook.
That responsibility belongs to Epic E1 (feature/e0-s1 → e1-webhook).
See: docs/epics/EPIC-CLICKUP-MIRROR-E1-webhook-hmac.md
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


# Ordered phase keys. Used as `metadata.current_phase` values and as labels
# in god_task_activity_log when a phase fails.
PHASES = (
    'members',
    'spaces',
    'structure',          # folders + lists (folderless + in-folder)
    'views',
    'field_defs',
    'tasks',
    'comments_time',
    'attachments_queued',
)


# ---------------------------------------------------------------------------
# Lazy client resolver — keeps tests free of ClickUp env vars
# ---------------------------------------------------------------------------

def _resolve_clickup(_clickup):
    """Return the injected ClickUp client; otherwise import the singleton.

    Tests inject `_clickup`. Production callers may omit it and we lazy-import
    `clickup_client.get_client()` (E0.S5). Failure to import surfaces as a
    bootstrap-wide error (phase='boot').
    """
    if _clickup is not None:
        return _clickup
    from clickup_client import get_client  # type: ignore
    return get_client()


# ---------------------------------------------------------------------------
# Sync-state upsert (god_clickup_sync_state, scope='bootstrap')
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
    """Upsert progress row in god_clickup_sync_state.

    PK = (scope='bootstrap', scope_id=job_id). All progress lives in
    `metadata` JSONB — including `outcome`, `current_phase`, `counters`,
    `errors[]`, `warnings[]`. `last_run_at` is updated at every checkpoint.

    PostgREST upsert: POST with `Prefer: resolution=merge-duplicates` on the
    composite key. Errors here are logged but never raised — sync state is
    best-effort observability, not a guard.
    """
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
        # _supa_fn doesn't accept extra_prefer (older signature / test stub) — retry without it.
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
# Phase helpers — each returns the number of rows upserted (or "would-upsert"
# in dry_run mode). All helpers swallow nothing: exceptions propagate up to
# the phase wrapper in run_bootstrap, which records the failure.
# ---------------------------------------------------------------------------

def _upsert_members(members, dry_run: bool, _supa_fn: Callable) -> int:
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
            'id': str(user['id']),
            'username': user.get('username'),
            'email': user.get('email'),
        }
        try:
            _supa_fn(
                'POST',
                'spalla_members?on_conflict=id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn('POST', 'spalla_members?on_conflict=id', row)
        count += 1
    return count


def _upsert_spaces(spaces, dry_run: bool, _supa_fn: Callable) -> int:
    if not spaces:
        return 0
    if dry_run:
        return len(spaces)
    count = 0
    for s in spaces:
        row = {
            'id': str(s['id']),
            'name': s.get('name'),
            'private': s.get('private', False),
        }
        try:
            _supa_fn(
                'POST',
                'god_spaces?on_conflict=id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn('POST', 'god_spaces?on_conflict=id', row)
        count += 1
    return count


def _upsert_folders(folders, space_id: str, dry_run: bool, _supa_fn: Callable) -> int:
    if not folders:
        return 0
    if dry_run:
        return len(folders)
    count = 0
    for f in folders:
        row = {
            'clickup_folder_id': str(f['id']),
            'space_id': str(space_id),
            'name': f.get('name'),
        }
        try:
            _supa_fn(
                'POST',
                'god_folders?on_conflict=clickup_folder_id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn(
                'POST',
                'god_folders?on_conflict=clickup_folder_id',
                row,
            )
        count += 1
    return count


def _upsert_lists(
    lists,
    space_id: str,
    folder_id: Optional[str],
    dry_run: bool,
    _supa_fn: Callable,
) -> int:
    if not lists:
        return 0
    if dry_run:
        return len(lists)
    count = 0
    for lst in lists:
        row = {
            'clickup_list_id': str(lst['id']),
            'space_id': str(space_id),
            'folder_id': str(folder_id) if folder_id else None,
            'name': lst.get('name'),
        }
        try:
            _supa_fn(
                'POST',
                'god_lists?on_conflict=clickup_list_id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn(
                'POST',
                'god_lists?on_conflict=clickup_list_id',
                row,
            )
        count += 1
    return count


def _upsert_views(
    views,
    parent_type: str,
    parent_id: str,
    dry_run: bool,
    _supa_fn: Callable,
) -> int:
    if not views:
        return 0
    if dry_run:
        return len(views)
    count = 0
    for v in views:
        row = {
            'clickup_view_id': str(v['id']),
            'parent_type': parent_type,
            'parent_id': str(parent_id),
            'name': v.get('name'),
            'type': v.get('type'),
        }
        try:
            _supa_fn(
                'POST',
                'god_views?on_conflict=clickup_view_id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn(
                'POST',
                'god_views?on_conflict=clickup_view_id',
                row,
            )
        count += 1
    return count


def _upsert_field_defs(
    defs,
    list_id: str,
    dry_run: bool,
    _supa_fn: Callable,
) -> int:
    if not defs:
        return 0
    if dry_run:
        return len(defs)
    count = 0
    for d in defs:
        row = {
            'list_id': str(list_id),
            'field_id': str(d['id']),
            'name': d.get('name'),
            'type': d.get('type'),
            'type_config': d.get('type_config') or {},
        }
        try:
            _supa_fn(
                'POST',
                'god_task_field_defs?on_conflict=list_id,field_id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn(
                'POST',
                'god_task_field_defs?on_conflict=list_id,field_id',
                row,
            )
        count += 1
    return count


def _upsert_comments(
    comments,
    task_id: str,
    dry_run: bool,
    _supa_fn: Callable,
) -> int:
    if not comments:
        return 0
    if dry_run:
        return len(comments)
    count = 0
    for c in comments:
        row = {
            'clickup_comment_id': str(c['id']),
            'task_id': task_id,
            'commenter_id': str((c.get('user') or {}).get('id') or ''),
            'text': c.get('comment_text') or c.get('comment') or '',
            'created_at_ms': c.get('date'),
        }
        try:
            _supa_fn(
                'POST',
                'god_task_comments?on_conflict=clickup_comment_id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn(
                'POST',
                'god_task_comments?on_conflict=clickup_comment_id',
                row,
            )
        count += 1
    return count


def _upsert_time_entries(
    entries,
    task_id: str,
    dry_run: bool,
    _supa_fn: Callable,
) -> int:
    if not entries:
        return 0
    if dry_run:
        return len(entries)
    count = 0
    for e in entries:
        row = {
            'clickup_entry_id': str(e['id']),
            'task_id': task_id,
            'user_id': str((e.get('user') or {}).get('id') or ''),
            'start_ms': e.get('start'),
            'end_ms': e.get('end'),
            'duration_ms': e.get('duration'),
        }
        try:
            _supa_fn(
                'POST',
                'god_task_time_entries?on_conflict=clickup_entry_id',
                row,
                extra_prefer='resolution=merge-duplicates',
            )
        except TypeError:
            _supa_fn(
                'POST',
                'god_task_time_entries?on_conflict=clickup_entry_id',
                row,
            )
        count += 1
    return count


def _queue_attachment(
    att,
    task_id: str,
    dry_run: bool,
    _supa_fn: Callable,
) -> int:
    """Enqueue an attachment row with download_status='pending'.

    The actual download is the responsibility of the E2 worker.
    """
    if not att or not att.get('id'):
        return 0
    if dry_run:
        return 1
    row = {
        'clickup_attachment_id': str(att['id']),
        'task_id': task_id,
        'url': att.get('url'),
        'title': att.get('title'),
        'mime_type': att.get('mimetype'),
        'size_bytes': att.get('size'),
        'download_status': 'pending',
    }
    try:
        _supa_fn(
            'POST',
            'god_task_attachments?on_conflict=clickup_attachment_id',
            row,
            extra_prefer='resolution=merge-duplicates',
        )
    except TypeError:
        _supa_fn(
            'POST',
            'god_task_attachments?on_conflict=clickup_attachment_id',
            row,
        )
    return 1


# ---------------------------------------------------------------------------
# Phase wrapper — try/except graceful degradation (AC8 / AC8.1 / AC8.2)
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
    """Execute one bootstrap phase. On exception, log + record + continue.

    AC8: failure of a single phase never aborts the run — return None and let
         the caller advance to the next phase.
    AC8.1: each failure inserts exactly 1 row in god_task_activity_log with
           event_type='bootstrap_phase_error', source='bootstrap', outcome='error'.
    AC8.2: each failure appends {phase, error_msg, ts} to metadata.errors[].
    """
    # E0.S9 fix: pre-checkpoint na entrada da fase (observabilidade).
    # Sem isso, transição entre fases longas (ex: field_defs → tasks) deixava
    # current_phase congelado no nome ANTERIOR até a fase nova terminar, e
    # observador externo não conseguia distinguir thread viva (em transição)
    # vs thread morta. Agora current_phase reflete o que está EXECUTANDO,
    # não o último que terminou.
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
        # checkpoint after every successful phase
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
        # AC8.2 — accumulate in metadata.errors[]
        metadata_errors.append({
            'phase': phase_name,
            'error_msg': err_msg,
            'ts': datetime.now(timezone.utc).isoformat(),
            'partial_count': partial,
        })
        # AC8.1 — one row in god_task_activity_log, never in dry_run
        if not dry_run:
            try:
                # event_id must be unique; use phase+job_id+ts.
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
        # Persist progress with last_error / errors_list
        _upsert_sync_state(
            job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
            current_phase=phase_name, counters=counters,
            outcome='running', last_error=err_msg,
            warnings_list=metadata_warnings,
            errors_list=metadata_errors,
            _supa_fn=_supa_fn,
        )
        return None


# ---------------------------------------------------------------------------
# Public: run_bootstrap
# ---------------------------------------------------------------------------

def _smoke_probe_write_read(supa_fn: Callable, job_id: str) -> None:
    """E0.S10 — Probe write+read end-to-end ANTES de processar workspace.

    Escreve 1 row em god_clickup_sync_state com scope='bootstrap' e
    scope_id='probe:<job>:<ts>' (prefixado pra distinguir do bootstrap real),
    lê de volta, e DELETA. Se write/read não funcionar (RLS bloqueio silencioso,
    schema mismatch, key inválida), raise antes de gastar horas processando ClickUp.

    Por que scope='bootstrap' e não 'probe': a CHECK constraint da tabela
    (migration 20260527010100) só permite scope IN ('global','list','folder',
    'space','bootstrap'). Usar 'probe' faria TODA execução falhar com HTTP 400
    independente da infra estar saudável (mismatch código×schema descoberto
    28/05). scope_id prefixado com 'probe:' garante zero colisão com o bootstrap
    real (que usa scope_id=<job_uuid> puro) e permite GC fácil de probes órfãos.

    Raises RuntimeError se write retornar 0 rows OU read retornar lista vazia.
    """
    # scope_id é VARCHAR(50) na migration. Formato 'probe:<job>:<ts>' com job_id
    # UUID completo (36 chars) + prefixo + ts estoura 50 (53 chars total) → PostgREST
    # devolve HTTP 400 ("value too long for type character varying(50)") e a mensagem
    # genérica do smoke probe cobre o erro de schema como se fosse RLS. Truncar pros
    # primeiros 8 chars do UUID dá unicidade suficiente combinado com epoch — colisão
    # exige 2 probes do MESMO job no MESMO segundo (impossível na prática).
    probe_scope_id = f"probe:{job_id[:8]}:{int(time.time())}"
    assert len(probe_scope_id) <= 50, (
        f"probe_scope_id too long: {len(probe_scope_id)} > 50 — "
        f"would violate VARCHAR(50) constraint on god_clickup_sync_state.scope_id"
    )
    probe_body = {
        'scope': 'bootstrap',
        'scope_id': probe_scope_id,
        'last_synced_at_ms': 0,
        'metadata': {'kind': 'smoke_probe', 'created_for_job': job_id},
    }
    try:
        # Step 1: INSERT
        resp = supa_fn('POST', 'god_clickup_sync_state', probe_body)
        status = getattr(resp, 'status_code', None)
        if status is not None and status not in (200, 201):
            raise RuntimeError(
                f"smoke probe INSERT failed: HTTP {status} — possible RLS block or "
                f"auth issue (check SUPABASE_SERVICE_KEY in Railway env). resp={resp!r}"
            )
        if isinstance(resp, list) and not resp:
            raise RuntimeError(
                "smoke probe INSERT returned empty list — RLS silent block "
                "(likely SUPABASE_SERVICE_KEY missing or policy not allowing role)"
            )
        # Step 2: SELECT pra confirmar leitura
        check = supa_fn(
            'GET',
            f"god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.{probe_scope_id}",
        )
        if not check or (isinstance(check, list) and not check):
            raise RuntimeError(
                "smoke probe SELECT returned empty — write claimed success but row "
                "not persisted (transaction rolled back? RLS read block?)"
            )
    finally:
        # Step 3: CLEANUP (delete probe row) — executa mesmo se INSERT/SELECT raise,
        # pra não vazar row de probe no Supabase se o write parcial deu certo.
        try:
            supa_fn(
                'DELETE',
                f"god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.{probe_scope_id}",
            )
        except Exception as cleanup_err:  # noqa: BLE001
            log.warning('smoke probe cleanup failed (non-fatal): %s', cleanup_err)
    log.info('smoke probe OK: write+read functional')


def run_bootstrap(
    team_id: str,
    dry_run: bool,
    scope: str,
    job_id: str,
    _supa_fn: Callable,
    _clickup: Optional[Any] = None,
) -> dict:
    """Run the full bootstrap sequence.

    Args:
        team_id: ClickUp workspace/team id (e.g. CLICKUP_TEAM_ID env var).
        dry_run: if True, no writes to god_* tables (sync_state still updated
                 for observability — it lives outside the mirrored dataset).
        scope: 'full' | 'structure_only'. Early-returns after field_defs when
               scope='structure_only'.
        job_id: UUID string written as god_clickup_sync_state.scope_id.
        _supa_fn: callable matching supabase_request signature.
                  Injecting it avoids circular import with 14-APP-server.
        _clickup: ClickUp client (E0.S5). Defaults to clickup_client.get_client().

    Returns: dict with final counters + outcome (also stored in sync_state).
    """
    counters: dict = {}
    metadata_errors: list = []
    metadata_warnings: list = []

    # Initial sync_state row — phase='starting'
    _upsert_sync_state(
        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
        current_phase='starting', counters=counters,
        outcome='running',
        warnings_list=metadata_warnings,
        errors_list=metadata_errors,
        _supa_fn=_supa_fn,
    )

    # AC10 — Best-effort PostgREST reload. rpc/exec_sql usually doesn't exist;
    # we MUST not block on its absence. Add a warning entry so operators
    # know to run `NOTIFY pgrst, 'reload schema';` manually before bootstrap.
    try:
        _supa_fn('POST', 'rpc/exec_sql', {'sql': "NOTIFY pgrst, 'reload schema';"})
    except Exception as e:  # noqa: BLE001
        msg = (
            f"reload_skipped: rpc/exec_sql not available — "
            f"recarregar manualmente via Supabase Dashboard ({type(e).__name__})"
        )
        log.warning(msg)
        metadata_warnings.append({
            'kind': 'reload_skipped',
            'msg': msg,
            'ts': datetime.now(timezone.utc).isoformat(),
        })

    # E0.S10 — SMOKE PROBE: validar write+read end-to-end ANTES de processar
    # workspace inteiro. Sem isso, RLS silent block ou schema mismatch (BR-2,
    # S10) passa batido por 14h+ até audit pós-bootstrap revelar 0 rows reais.
    # Probe escreve 1 row em god_clickup_sync_state (mesma tabela do progress),
    # lê de volta, e DELETA. Se write+read não funcionar, raise antes de gastar
    # horas processando ClickUp.
    if not dry_run:
        try:
            _smoke_probe_write_read(_supa_fn, job_id)
        except RuntimeError as probe_err:
            err_msg = f"{type(probe_err).__name__}: {probe_err}"
            log.error('bootstrap SMOKE PROBE failed: %s', err_msg)
            metadata_errors.append({
                'phase': 'smoke_probe',
                'error_msg': err_msg,
                'ts': datetime.now(timezone.utc).isoformat(),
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

    # Resolve ClickUp client. If even this fails we record a bootstrap-level
    # error and abort early (cannot do anything without a client).
    try:
        clickup = _resolve_clickup(_clickup)
    except Exception as e:  # noqa: BLE001
        err_msg = f"{type(e).__name__}: {e}"
        log.exception('bootstrap could not resolve ClickUp client: %s', err_msg)
        metadata_errors.append({
            'phase': 'boot',
            'error_msg': err_msg,
            'ts': datetime.now(timezone.utc).isoformat(),
            'partial_count': 0,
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

    # =============================================================
    # PHASE 1 — members
    # =============================================================
    def _phase_members():
        team = clickup.get_team(team_id) or {}
        members = team.get('members') or []
        counters['members'] = _upsert_members(members, dry_run, _supa_fn)
        return counters['members']

    _run_phase('members', _phase_members, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =============================================================
    # PHASE 2 — spaces
    # =============================================================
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

    # =============================================================
    # PHASE 3 — folders + lists (folderless + in-folder)
    # =============================================================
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

    # =============================================================
    # PHASE 4 — views (loop spaces + folders + lists as parents)
    # =============================================================
    def _phase_views():
        # AC8 — phase-level granularity: any exception (e.g. list_views, upsert)
        # propagates to _run_phase, which records the failure and continues to
        # the next phase. Do NOT swallow per-parent errors here; that would
        # mask a phase-wide outage as success.
        v_count = 0
        for space in spaces:
            sid = str(space['id'])
            views = clickup.list_views('space', sid) or []
            v_count += _upsert_views(views, 'space', sid, dry_run, _supa_fn)
        for folder, _sid in all_folders:
            fid = str(folder['id'])
            views = clickup.list_views('folder', fid) or []
            v_count += _upsert_views(views, 'folder', fid, dry_run, _supa_fn)
        for lst, _sid, _fid in all_lists:
            lid = str(lst['id'])
            views = clickup.list_views('list', lid) or []
            v_count += _upsert_views(views, 'list', lid, dry_run, _supa_fn)
        counters['views'] = v_count
        return v_count

    _run_phase('views', _phase_views, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =============================================================
    # PHASE 5 — custom field defs (per list)
    # =============================================================
    def _phase_field_defs():
        # AC8 — phase-level granularity (see _phase_views).
        d_count = 0
        for lst, _sid, _fid in all_lists:
            lid = str(lst['id'])
            defs = clickup.list_custom_fields(lid) or []
            d_count += _upsert_field_defs(defs, lid, dry_run, _supa_fn)
        counters['field_defs'] = d_count
        return d_count

    _run_phase('field_defs', _phase_field_defs, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =============================================================
    # SCOPE GATE — structure_only stops here (AC4 + LOW-6)
    # field_defs are part of STRUCTURE, hence after the gate is the
    # correct semantic.
    # =============================================================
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

    # =============================================================
    # PHASE 6 — tasks (paginated, batch=100, via apply_task_snapshot)
    # =============================================================
    # Tasks we successfully ingested — used by comments/time/attachments phases.
    # Each entry: {'clickup_task_id': str, 'attachments': [...]}
    seen_tasks: list = []

    def _phase_tasks():
        # Lazy import to avoid heavy boot cost when tests stub _supa_fn but
        # never trigger this phase (e.g. structure_only).
        try:
            from clickup_apply import apply_task_snapshot  # type: ignore
        except Exception as ie:  # noqa: BLE001
            raise RuntimeError(f"clickup_apply unavailable: {ie}")

        t_count = 0
        lists_done = 0
        total_lists = len(all_lists)
        # Hint to clickup_apply: reuse our injected supa + clickup. The
        # callable must match the apply signature (lambda for _clickup_fn).
        _clickup_lambda = lambda: clickup  # noqa: E731

        for lst, _sid, _fid in all_lists:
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
                        seen_tasks.append({
                            'clickup_task_id': str(t.get('id') or ''),
                            'attachments': t.get('attachments') or [],
                        })
                        t_count += 1
                    except Exception as te:  # noqa: BLE001
                        # Per-task failure must not break the whole pagination
                        # (idempotent re-run will retry). Log + continue.
                        log.warning('apply_task_snapshot(task=%s) failed: %s',
                                    (t.get('id') if isinstance(t, dict) else '?'), te)
                page += 1
            # E0.S9 fix: checkpoint POR LIST (não por 500 tasks).
            # Workspace com lists pequenas (~41 tasks/list) nunca atingia o
            # gate de 500 → nenhum checkpoint intermediário → last_run_at
            # congelava por minutos. Agora atualiza a cada list (118 ticks
            # em workspace Allin), nunca passa de ~30s sem update.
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
                # Checkpoint failure non-fatal — log e continua.
                log.warning('checkpoint failed at list %s/%s: %s',
                            lists_done, total_lists, ckpt_err)
        counters['tasks'] = t_count
        counters['lists_processed'] = lists_done
        return t_count

    _run_phase('tasks', _phase_tasks, job_id=job_id, team_id=team_id,
               dry_run=dry_run, scope=scope, counters=counters,
               metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =============================================================
    # PHASE 7 — comments + time entries (per task)
    # =============================================================
    def _phase_comments_time():
        c_count = 0
        e_count = 0
        tasks_done = 0
        total_tasks = len(seen_tasks)
        # E0.S9 fix: checkpoint a cada 50 tasks processadas (cadence visível).
        CHECKPOINT_EVERY = 50
        for task in seen_tasks:
            tid = task['clickup_task_id']
            if not tid:
                continue
            try:
                comments = clickup.list_comments(tid) or []
                c_count += _upsert_comments(comments, tid, dry_run, _supa_fn)
            except Exception as ve:  # noqa: BLE001
                log.warning('list_comments(task=%s) failed: %s', tid, ve)
            try:
                entries = clickup.list_time_entries(team_id=team_id, task_id=tid) or []
                e_count += _upsert_time_entries(entries, tid, dry_run, _supa_fn)
            except Exception as ve:  # noqa: BLE001
                log.warning('list_time_entries(task=%s) failed: %s', tid, ve)
            tasks_done += 1
            if tasks_done % CHECKPOINT_EVERY == 0 or tasks_done == total_tasks:
                counters['comments'] = c_count
                counters['time_entries'] = e_count
                counters['comments_tasks_processed'] = tasks_done
                counters['comments_tasks_total'] = total_tasks
                try:
                    _upsert_sync_state(
                        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
                        current_phase='comments_time', counters=counters,
                        outcome='running',
                        warnings_list=metadata_warnings,
                        errors_list=metadata_errors,
                        _supa_fn=_supa_fn,
                    )
                except Exception as ckpt_err:  # noqa: BLE001
                    log.warning('checkpoint failed at task %s/%s: %s',
                                tasks_done, total_tasks, ckpt_err)
        counters['comments'] = c_count
        counters['time_entries'] = e_count
        counters['comments_tasks_processed'] = tasks_done
        return c_count + e_count

    _run_phase('comments_time', _phase_comments_time,
               job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
               counters=counters, metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # =============================================================
    # PHASE 8 — attachments (queue only; no bytes downloaded here)
    # =============================================================
    def _phase_attachments_queued():
        a_count = 0
        tasks_done = 0
        total_tasks = len(seen_tasks)
        # E0.S9 fix: checkpoint a cada 50 tasks (cadence visível)
        CHECKPOINT_EVERY = 50
        for task in seen_tasks:
            tid = task['clickup_task_id']
            for att in (task['attachments'] or []):
                try:
                    a_count += _queue_attachment(att, tid, dry_run, _supa_fn)
                except Exception as ve:  # noqa: BLE001
                    log.warning('_queue_attachment(task=%s, att=%s) failed: %s',
                                tid, (att.get('id') if isinstance(att, dict) else '?'), ve)
            tasks_done += 1
            if tasks_done % CHECKPOINT_EVERY == 0 or tasks_done == total_tasks:
                counters['attachments'] = a_count
                counters['attachments_tasks_processed'] = tasks_done
                try:
                    _upsert_sync_state(
                        job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
                        current_phase='attachments_queued', counters=counters,
                        outcome='running',
                        warnings_list=metadata_warnings,
                        errors_list=metadata_errors,
                        _supa_fn=_supa_fn,
                    )
                except Exception as ckpt_err:  # noqa: BLE001
                    log.warning('checkpoint failed at task %s/%s: %s',
                                tasks_done, total_tasks, ckpt_err)
        counters['attachments'] = a_count
        counters['attachments_tasks_processed'] = tasks_done
        return a_count

    _run_phase('attachments_queued', _phase_attachments_queued,
               job_id=job_id, team_id=team_id, dry_run=dry_run, scope=scope,
               counters=counters, metadata_errors=metadata_errors,
               metadata_warnings=metadata_warnings, _supa_fn=_supa_fn)

    # AC11: webhook registration is intentionally NOT done here.
    # That is the responsibility of Epic E1 (feature/e0-s1 → e1-webhook).
    # See: docs/epics/EPIC-CLICKUP-MIRROR-E1-webhook-hmac.md

    # =============================================================
    # FINAL — outcome resolution
    # =============================================================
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
