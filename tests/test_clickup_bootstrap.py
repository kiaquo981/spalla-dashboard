"""Tests for app.backend.clickup_bootstrap (Story E0.S7).

Coverage:
  - AC1 (HTTP layer in server.py is smoke-only here; this file targets the runner)
  - AC3: dry_run completes with zero writes to god_* tables
  - AC4: scope='structure_only' early-returns after field_defs, never touches
         tasks/comments/time/attachments
  - AC5: scope='full' queues attachments with download_status='pending'
  - AC6: idempotency (two runs produce same counters)
  - AC7: progress visible — sync_state row is upserted per phase with metadata
  - AC8: graceful degradation — one phase fails, the rest continue
  - AC8.1: phase failure inserts exactly 1 row in god_task_activity_log
           (event_type='bootstrap_phase_error', source='bootstrap',
            outcome='error')
  - AC8.2: metadata.errors[] accumulates across multiple failed phases
  - AC9: outcome='finished' (zero errors) vs 'finished_with_errors'
  - AC10: rpc/exec_sql best-effort — failure adds reload_skipped warning
  - AC11: zero calls referencing 'webhook'/'register'/'delete_webhook'

Stdlib-only. apply_task_snapshot is monkey-patched via the bootstrap module
namespace so we never need real Supabase or real ClickUp.
"""

from __future__ import annotations

import os
import sys
import importlib
import json

import pytest


# Make app/backend importable (mirrors tests/test_clickup_client.py pattern).
BACKEND_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'app', 'backend',
)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import clickup_bootstrap  # noqa: E402
from clickup_bootstrap import run_bootstrap  # noqa: E402


# ---------------------------------------------------------------------------
# Mocks
# ---------------------------------------------------------------------------

class MockSupaFn:
    """Records every supabase_request call. Returns sensible defaults."""

    def __init__(self):
        self.calls: list = []
        # latest sync_state row payload (per upsert) — last-write-wins
        self.last_sync_state: dict = {}
        # accumulated history of metadata.errors (mirrors metadata across upserts)
        self.sync_state_history: list = []
        # rpc/exec_sql behavior: if True, raise to exercise AC10 best-effort path
        self.fail_exec_sql = True

    def __call__(self, method, path, body=None, **kwargs):
        self.calls.append({
            'method': method,
            'path': path,
            'body': body,
            'kwargs': kwargs,
        })
        if 'rpc/exec_sql' in path:
            if self.fail_exec_sql:
                raise RuntimeError('PGRST202: exec_sql not found')
            return []
        # E0.S10 smoke probe simula write+read OK:
        # POST god_clickup_sync_state retorna lista com row (não vazia)
        # GET god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.probe:* → SELECT do probe.
        # (Fix 28/05: scope='bootstrap' com scope_id prefixado 'probe:' pra
        # respeitar CHECK constraint da migration que só permite scope IN
        # ('global','list','folder','space','bootstrap').)
        if path.startswith('god_clickup_sync_state'):
            if method == 'POST' and isinstance(body, dict):
                self.last_sync_state = body
                self.sync_state_history.append(body)
                # Simula PostgREST return=representation com 1 row
                return [{'id': len(self.sync_state_history),
                        'scope': body.get('scope', 'bootstrap'),
                        'scope_id': body.get('scope_id', 'mock'),
                        **body}]
            if method == 'GET' and 'scope_id=eq.probe:' in path:
                # Smoke probe SELECT: retorna row pra simular write OK
                return [{'scope': 'bootstrap', 'scope_id': 'probe:mock'}]
            if method == 'DELETE':
                return []
            return []
        return []

    # convenience filters ----------------------------------------------------

    def writes_to(self, table_prefix: str) -> list:
        """Return POST/PATCH/PUT calls whose path starts with table_prefix."""
        out = []
        for c in self.calls:
            if c['method'] in ('POST', 'PATCH', 'PUT') \
                    and c['path'].startswith(table_prefix):
                out.append(c)
        return out

    def god_writes(self) -> list:
        """All write calls touching god_* tables EXCEPT sync_state (which is
        observability, not a mirrored table)."""
        out = []
        for c in self.calls:
            if c['method'] not in ('POST', 'PATCH', 'PUT'):
                continue
            p = c['path']
            if not p.startswith('god_'):
                continue
            if p.startswith('god_clickup_sync_state'):
                continue
            out.append(c)
        return out


class MockClickUp:
    """Stub ClickUp client with fixed-shape data.

    1 team / 2 members
    2 spaces / 1 folder (in space 1) / 3 lists total (2 folderless, 1 in folder)
    2 views per space, 1 per folder/list
    2 custom field defs per list
    5 tasks total in list 1, 0 elsewhere (paginated as 1 page)
    1 comment + 1 time_entry per task
    1 attachment on task #1
    """

    def __init__(self):
        self.calls: list = []

    def _log(self, name, *args, **kwargs):
        self.calls.append({'method': name, 'args': args, 'kwargs': kwargs})

    def get_team(self, team_id):
        self._log('get_team', team_id)
        return {
            'id': team_id,
            'members': [
                {'user': {'id': 1, 'username': 'alice', 'email': 'a@x'}},
                {'user': {'id': 2, 'username': 'bob', 'email': 'b@x'}},
            ],
        }

    def list_spaces(self, team_id):
        self._log('list_spaces', team_id)
        return [
            {'id': 'space-1', 'name': 'Space One', 'private': False},
            {'id': 'space-2', 'name': 'Space Two', 'private': False},
        ]

    def list_folders(self, space_id):
        self._log('list_folders', space_id)
        if space_id == 'space-1':
            return [{'id': 'folder-1', 'name': 'Folder One'}]
        return []

    def list_folderless_lists(self, space_id):
        self._log('list_folderless_lists', space_id)
        if space_id == 'space-1':
            return [{'id': 'list-1', 'name': 'List One'}]
        return [{'id': 'list-2', 'name': 'List Two'}]

    def list_lists(self, folder_id):
        self._log('list_lists', folder_id)
        if folder_id == 'folder-1':
            return [{'id': 'list-3', 'name': 'List Three'}]
        return []

    def list_views(self, parent_type, parent_id):
        self._log('list_views', parent_type, parent_id)
        return [{'id': f'view-{parent_type}-{parent_id}', 'name': 'V', 'type': 'list'}]

    def list_custom_fields(self, list_id):
        self._log('list_custom_fields', list_id)
        return [
            {'id': f'field-{list_id}-a', 'name': 'Status', 'type': 'drop_down'},
            {'id': f'field-{list_id}-b', 'name': 'Notes', 'type': 'text'},
        ]

    def list_tasks(self, list_id, page=0, include_closed=True, subtasks=True):
        self._log('list_tasks', list_id, page=page)
        if list_id == 'list-1' and page == 0:
            return [
                {
                    'id': f'task-{i}',
                    'name': f'Task {i}',
                    'list': {'id': 'list-1'},
                    'attachments': (
                        [{'id': 'att-1', 'url': 'http://x', 'title': 'a.png',
                          'mimetype': 'image/png', 'size': 100}]
                        if i == 0 else []
                    ),
                }
                for i in range(5)
            ]
        return []

    def list_comments(self, task_id):
        self._log('list_comments', task_id)
        return [
            {'id': f'c-{task_id}', 'comment_text': 'hi', 'user': {'id': 1},
             'date': 1700000000000},
        ]

    def list_time_entries(self, team_id=None, task_id=None, **kwargs):
        self._log('list_time_entries', team_id, task_id)
        return [
            {'id': f't-{task_id}', 'user': {'id': 1},
             'start': 1700000000000, 'end': 1700000060000, 'duration': 60000},
        ]


@pytest.fixture(autouse=True)
def _patch_apply_task_snapshot(monkeypatch):
    """Inject a fake apply_task_snapshot so we never touch real Supabase."""
    calls = []

    def fake_apply(t, source, dry_run=False, _supa_fn=None, _clickup_fn=None):
        calls.append({
            'task_id': t.get('id'),
            'source': source,
            'dry_run': dry_run,
            'supa_called': _supa_fn is not None,
            'clickup_called': _clickup_fn is not None,
        })
        # Mirror the SPEC: when not dry_run, apply_task_snapshot would write to
        # god_tasks. We simulate that via the injected supa.
        if not dry_run and _supa_fn is not None:
            _supa_fn('POST', 'god_tasks?on_conflict=operon_id', {
                'operon_id': t.get('id'),
            })
        return {'outcome': 'created', 'tables_touched': ['god_tasks']}

    # Patch the inner import inside clickup_bootstrap._phase_tasks (lazy import)
    import sys as _sys
    fake_module = type(_sys)('clickup_apply')
    fake_module.apply_task_snapshot = fake_apply
    monkeypatch.setitem(_sys.modules, 'clickup_apply', fake_module)
    yield calls


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_run_bootstrap_dry_run_zero_writes(_patch_apply_task_snapshot):
    """AC3 — dry_run=True writes nothing to god_* tables."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    result = run_bootstrap(
        team_id='team-x', dry_run=True, scope='full', job_id='job-dry',
        _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'
    # Zero writes to god_* (excluding sync_state)
    writes = supa.god_writes()
    assert writes == [], f'expected no god_* writes in dry_run, got: {writes}'
    # spalla_members also untouched
    member_writes = [c for c in supa.calls
                     if c['method'] == 'POST'
                     and c['path'].startswith('spalla_members')]
    assert member_writes == []
    # But sync_state IS updated (observability)
    sync_writes = [c for c in supa.calls
                   if c['path'].startswith('god_clickup_sync_state')]
    assert len(sync_writes) >= 2  # at minimum: starting + finished


def test_run_bootstrap_full_calls_apply_task_snapshot(_patch_apply_task_snapshot):
    """AC5 — full scope calls apply_task_snapshot per task with source='bootstrap'."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    run_bootstrap(
        team_id='team-x', dry_run=False, scope='full', job_id='job-full',
        _supa_fn=supa, _clickup=clickup,
    )
    # 5 tasks in list-1 should be processed
    assert len(_patch_apply_task_snapshot) == 5
    for c in _patch_apply_task_snapshot:
        assert c['source'] == 'bootstrap'
        assert c['dry_run'] is False
        assert c['supa_called'] is True
        # _clickup_fn must be a callable returning the client (lambda)
        assert c['clickup_called'] is True


def test_run_bootstrap_structure_only_skips_tasks(_patch_apply_task_snapshot):
    """AC4 — scope='structure_only' early-returns after field_defs."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    result = run_bootstrap(
        team_id='team-x', dry_run=False, scope='structure_only',
        job_id='job-struct', _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'
    # No task processing at all
    assert len(_patch_apply_task_snapshot) == 0
    # No writes to task-child tables
    bad_tables = ('god_task_comments', 'god_task_time_entries',
                  'god_task_attachments')
    for c in supa.calls:
        if c['method'] in ('POST', 'PATCH', 'PUT'):
            for bad in bad_tables:
                assert not c['path'].startswith(bad), \
                    f'structure_only must not write to {bad}, got {c}'
    # But structure WAS written: spaces, folders, lists, views, field_defs
    structure_tables = ('god_spaces', 'god_folders', 'god_lists',
                        'god_views', 'god_task_field_defs')
    for t in structure_tables:
        assert supa.writes_to(t), f'expected writes to {t}'


def test_run_bootstrap_full_queues_attachments(_patch_apply_task_snapshot):
    """AC5 — full scope upserts attachments with download_status='pending'."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    run_bootstrap(
        team_id='team-x', dry_run=False, scope='full', job_id='job-att',
        _supa_fn=supa, _clickup=clickup,
    )
    att_writes = supa.writes_to('god_task_attachments')
    assert len(att_writes) == 1, f'expected 1 attachment queued, got {att_writes}'
    assert att_writes[0]['body']['download_status'] == 'pending'
    assert att_writes[0]['body']['clickup_attachment_id'] == 'att-1'


def test_run_bootstrap_phase_error_continues(_patch_apply_task_snapshot):
    """AC8 — one phase fails, the rest continue, outcome=finished_with_errors."""
    supa = MockSupaFn()
    clickup = MockClickUp()

    # Force phase 'views' to fail by replacing the method.
    def broken_views(*_a, **_k):
        raise RuntimeError('list_views down')
    clickup.list_views = broken_views  # type: ignore[assignment]

    result = run_bootstrap(
        team_id='team-x', dry_run=False, scope='full', job_id='job-err',
        _supa_fn=supa, _clickup=clickup,
    )
    # Bootstrap completed (didn't blow up)
    assert result['outcome'] == 'finished_with_errors'
    # Subsequent phases still ran (tasks, comments, time, attachments)
    assert len(_patch_apply_task_snapshot) == 5  # tasks still processed


def test_run_bootstrap_phase_error_logs_to_activity_log(_patch_apply_task_snapshot):
    """AC8.1 — phase failure writes exactly 1 row to god_task_activity_log."""
    supa = MockSupaFn()
    clickup = MockClickUp()

    def broken_views(*_a, **_k):
        raise RuntimeError('views down')
    clickup.list_views = broken_views  # type: ignore[assignment]

    run_bootstrap(
        team_id='team-x', dry_run=False, scope='full', job_id='job-log',
        _supa_fn=supa, _clickup=clickup,
    )
    log_writes = [c for c in supa.calls
                  if c['method'] == 'POST'
                  and c['path'].startswith('god_task_activity_log')]
    assert len(log_writes) == 1, f'expected 1 activity_log insert, got {log_writes}'
    body = log_writes[0]['body']
    assert body['event_type'] == 'bootstrap_phase_error'
    assert body['source'] == 'bootstrap'
    assert body['outcome'] == 'error'
    assert body['task_id'] is None
    assert body['payload']['phase'] == 'views'
    assert 'views down' in body['payload']['error_msg']


def test_run_bootstrap_metadata_errors_accumulates(_patch_apply_task_snapshot):
    """AC8.2 — multiple phase failures append to metadata.errors[].

    We force TWO distinct phase failures (views + field_defs) and verify both
    entries appear in metadata.errors[] of the final sync_state row.
    """
    supa = MockSupaFn()
    clickup = MockClickUp()

    # Phase-level failure for 'views' — clickup.list_views raises
    def broken_views(*_a, **_k):
        raise RuntimeError('views down')
    clickup.list_views = broken_views  # type: ignore[assignment]

    # Phase-level failure for 'field_defs' — _upsert_field_defs raises
    import clickup_bootstrap as cb_mod
    real_upsert = cb_mod._upsert_field_defs

    def boom_upsert(*_a, **_k):
        raise RuntimeError('field_defs upsert down')
    cb_mod._upsert_field_defs = boom_upsert  # type: ignore[assignment]
    try:
        run_bootstrap(
            team_id='team-x', dry_run=False, scope='full', job_id='job-acc',
            _supa_fn=supa, _clickup=clickup,
        )
    finally:
        cb_mod._upsert_field_defs = real_upsert  # type: ignore[assignment]

    final = supa.last_sync_state
    errors = final.get('metadata', {}).get('errors', [])
    phases = [e.get('phase') for e in errors]
    assert 'views' in phases
    assert 'field_defs' in phases
    assert len(errors) >= 2
    # Each entry has the expected shape
    for e in errors:
        assert 'phase' in e and 'error_msg' in e and 'ts' in e


def test_run_bootstrap_outcome_finished_when_zero_errors(_patch_apply_task_snapshot):
    """AC9 — happy path produces outcome='finished'."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    result = run_bootstrap(
        team_id='team-x', dry_run=False, scope='full', job_id='job-ok',
        _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'
    final = supa.last_sync_state
    assert final['metadata']['outcome'] == 'finished'
    assert final['metadata']['current_phase'] == 'finished'


def test_run_bootstrap_outcome_finished_with_errors(_patch_apply_task_snapshot):
    """AC9 — at least one phase failure produces outcome='finished_with_errors'."""
    supa = MockSupaFn()
    clickup = MockClickUp()

    import clickup_bootstrap as cb
    real_spaces = cb._upsert_spaces

    def boom(*_a, **_k):
        raise RuntimeError('boom')
    cb._upsert_spaces = boom  # type: ignore[assignment]
    try:
        result = run_bootstrap(
            team_id='team-x', dry_run=False, scope='full', job_id='job-fwe',
            _supa_fn=supa, _clickup=clickup,
        )
    finally:
        cb._upsert_spaces = real_spaces  # type: ignore[assignment]
    assert result['outcome'] == 'finished_with_errors'


def test_run_bootstrap_reload_skip_does_not_block(_patch_apply_task_snapshot):
    """AC10 — rpc/exec_sql failure adds a reload_skipped warning, never aborts."""
    supa = MockSupaFn()
    supa.fail_exec_sql = True  # explicit (default already True)
    clickup = MockClickUp()
    result = run_bootstrap(
        team_id='team-x', dry_run=False, scope='structure_only',
        job_id='job-warn', _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'
    final = supa.last_sync_state
    warnings = final.get('metadata', {}).get('warnings', [])
    kinds = [w.get('kind') for w in warnings]
    assert 'reload_skipped' in kinds


def test_run_bootstrap_no_webhook_registration(_patch_apply_task_snapshot):
    """AC11 — runner makes zero calls referencing webhook registration."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    run_bootstrap(
        team_id='team-x', dry_run=False, scope='full', job_id='job-aw',
        _supa_fn=supa, _clickup=clickup,
    )
    for c in supa.calls:
        path_lower = (c['path'] or '').lower()
        body_str = json.dumps(c.get('body') or {}).lower()
        # No calls referencing webhook ANYWHERE (paths or bodies)
        assert 'webhook' not in path_lower, f'unexpected webhook path: {c}'
        assert 'register_webhook' not in body_str
    for c in clickup.calls:
        assert 'webhook' not in c['method'].lower(), \
            f'unexpected clickup method: {c}'


def test_run_bootstrap_idempotent_counter(_patch_apply_task_snapshot):
    """AC6 — two consecutive runs over the same mock data produce same counters."""
    supa_a = MockSupaFn()
    supa_b = MockSupaFn()
    ck_a = MockClickUp()
    ck_b = MockClickUp()

    r1 = run_bootstrap(team_id='t', dry_run=False, scope='full',
                       job_id='j1', _supa_fn=supa_a, _clickup=ck_a)
    r2 = run_bootstrap(team_id='t', dry_run=False, scope='full',
                       job_id='j2', _supa_fn=supa_b, _clickup=ck_b)
    assert r1['counters']['tasks'] == r2['counters']['tasks']
    assert r1['counters']['spaces'] == r2['counters']['spaces']
    assert r1['counters']['lists'] == r2['counters']['lists']


def test_run_bootstrap_sync_state_created_with_scope_bootstrap(_patch_apply_task_snapshot):
    """AC7 — at least one upsert in god_clickup_sync_state with scope=bootstrap."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    run_bootstrap(team_id='t', dry_run=False, scope='full',
                  job_id='j-progress', _supa_fn=supa, _clickup=clickup)
    # Filtrar SÓ os writes do bootstrap real (smoke probe E0.S10 também escreve
    # em god_clickup_sync_state com scope='bootstrap' mas scope_id prefixado
    # 'probe:' — exclui via scope_id puro = job_id sem prefixo).
    sync_writes = [c for c in supa.calls
                   if c['method'] == 'POST'
                   and c['path'].startswith('god_clickup_sync_state')
                   and c.get('body', {}).get('scope') == 'bootstrap'
                   and not c.get('body', {}).get('scope_id', '').startswith('probe:')]
    assert len(sync_writes) >= 2
    # All carry scope='bootstrap' and the right scope_id
    for c in sync_writes:
        assert c['body']['scope'] == 'bootstrap'
        assert c['body']['scope_id'] == 'j-progress'
    # current_phase advances — at minimum touches 'finished' at the end
    phases_seen = [c['body']['metadata']['current_phase'] for c in sync_writes]
    assert 'finished' in phases_seen


def test_smoke_probe_uses_scope_bootstrap_not_probe(_patch_apply_task_snapshot):
    """Regression guard — smoke probe MUST use scope='bootstrap' (CHECK constraint
    only allows IN ('global','list','folder','space','bootstrap'); scope='probe'
    would always fail with HTTP 400 in prod). scope_id MUST be prefixed 'probe:'
    so the probe row is distinguishable from real bootstrap state for filtering
    and GC.

    Caso histórico: 2026-05-28 — todo bootstrap pós-deploy E0.S10 falhou em 1s
    com 'smoke probe INSERT failed: HTTP 400' até este fix. Mensagem mentia
    sobre RLS/auth; era CHECK constraint violation.
    """
    supa = MockSupaFn()
    clickup = MockClickUp()
    run_bootstrap(team_id='t', dry_run=False, scope='full',
                  job_id='j-probe-test', _supa_fn=supa, _clickup=clickup)

    probe_writes = [c for c in supa.calls
                    if c['method'] == 'POST'
                    and c['path'].startswith('god_clickup_sync_state')
                    and c.get('body', {}).get('scope_id', '').startswith('probe:')]
    assert len(probe_writes) >= 1, 'smoke probe never wrote'
    for c in probe_writes:
        # Must be 'bootstrap' (in CHECK), NEVER 'probe' (not in CHECK).
        assert c['body']['scope'] == 'bootstrap', (
            f"smoke probe used scope={c['body']['scope']!r} — must be 'bootstrap' "
            f"to satisfy CHECK constraint of god_clickup_sync_state"
        )
        # scope_id must carry the 'probe:' prefix + job_id prefix for traceability.
        # Code uses job_id[:8] to fit VARCHAR(50) — test job_id 'j-probe-test' yields
        # 'probe:j-probe-:<ts>' (8 chars from 'j-probe-test'[:8] = 'j-probe-').
        assert c['body']['scope_id'].startswith('probe:j-probe-'), (
            f"smoke probe scope_id={c['body']['scope_id']!r} missing 'probe:<job_prefix>:' prefix"
        )
        # scope_id is VARCHAR(50) on god_clickup_sync_state. Code MUST keep it ≤ 50
        # even when job_id is a full UUID (36 chars). The previous formulation
        # f'probe:{job_id}:{ts}' produced 53 chars → HTTP 400 in prod (28/05).
        assert len(c['body']['scope_id']) <= 50, (
            f"smoke probe scope_id={c['body']['scope_id']!r} has "
            f"{len(c['body']['scope_id'])} chars > 50 — violates VARCHAR(50)"
        )

    # Cleanup DELETE must use scope=bootstrap + same scope_id (not scope=probe).
    probe_deletes = [c for c in supa.calls
                     if c['method'] == 'DELETE'
                     and c['path'].startswith('god_clickup_sync_state')
                     and 'scope_id=eq.probe:' in c['path']]
    assert len(probe_deletes) >= 1, 'smoke probe never cleaned up'
    for c in probe_deletes:
        assert 'scope=eq.bootstrap' in c['path'], (
            f"smoke probe DELETE path={c['path']!r} — must filter scope=eq.bootstrap"
        )
        assert 'scope=eq.probe' not in c['path'], (
            'smoke probe DELETE still references obsolete scope=probe'
        )


def test_smoke_probe_scope_id_fits_varchar50_with_full_uuid(_patch_apply_task_snapshot):
    """Regression guard — scope_id MUST fit VARCHAR(50) even when job_id is a full
    36-char UUID (the real-world case from POST /bootstrap-full).

    Caso histórico: PR #737 corrigiu o scope='probe' mas manteve scope_id usando
    job_id completo. Em prod com UUID real, scope_id virava 53 chars ('probe:'+36+':'+10)
    e estourava VARCHAR(50) → HTTP 400 → smoke probe falhava sempre. Detectado
    28/05 19:21 UTC quando jobs com UUID real continuaram erro mesmo após snapshot
    Railway refrescado. Tests anteriores usavam job_id 'j-probe-test' (12 chars) e
    nunca dispararam o overflow.
    """
    real_uuid = '56112637-5128-4335-ba99-26c08f7e5388'  # 36 chars, formato POST real
    supa = MockSupaFn()
    clickup = MockClickUp()
    run_bootstrap(team_id='t', dry_run=False, scope='full',
                  job_id=real_uuid, _supa_fn=supa, _clickup=clickup)

    probe_writes = [c for c in supa.calls
                    if c['method'] == 'POST'
                    and c['path'].startswith('god_clickup_sync_state')
                    and c.get('body', {}).get('scope_id', '').startswith('probe:')]
    assert len(probe_writes) >= 1, 'smoke probe never wrote with real UUID'
    for c in probe_writes:
        scope_id = c['body']['scope_id']
        assert len(scope_id) <= 50, (
            f"REGRESSION: scope_id={scope_id!r} has {len(scope_id)} chars > 50 — "
            f"would fail in prod with HTTP 400 (value too long for VARCHAR(50))"
        )
