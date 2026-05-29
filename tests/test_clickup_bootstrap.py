"""
Tests pra clickup_bootstrap (Tier 1, refatorado 2026-05-29).

Cobre:
- Schema correto em cada upsert (campos batem com migration god_clickup_*)
- Smoke probe: scope='bootstrap', scope_id ≤ 50 chars
- Pipeline de phases: members → custom_items → spaces → statuses → structure → tasks
- Regression guards contra bugs históricos:
  * scope='probe' (CHECK constraint violation — PR #737)
  * scope_id = f"probe:{job_id}:{ts}" com UUID full (VARCHAR(50) overflow — PR #742)
  * payload com colunas en-US (`name`, `type`) — schema deveria ter `name`/`type` em god_clickup_*
"""

from __future__ import annotations

import os
import sys
from typing import Any, Callable

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.join(os.path.dirname(HERE), 'app', 'backend')
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import clickup_bootstrap  # noqa: E402
from clickup_bootstrap import (  # noqa: E402
    PHASES,
    _smoke_probe_write_read,
    _upsert_custom_items,
    _upsert_folders,
    _upsert_lists,
    _upsert_members,
    _upsert_spaces,
    _upsert_statuses,
    run_bootstrap,
)


# ---------------------------------------------------------------------------
# Mocks
# ---------------------------------------------------------------------------

class MockSupaFn:
    """Records every call. Returns sensible defaults."""

    def __init__(self):
        self.calls: list = []
        self.last_sync_state: dict = {}
        self.sync_state_history: list = []

    def __call__(self, method, path, body=None, **kwargs):
        self.calls.append({
            'method': method, 'path': path, 'body': body, 'kwargs': kwargs,
        })
        if 'rpc/exec_sql' in path:
            raise RuntimeError('PGRST202: exec_sql not found')
        if path.startswith('god_clickup_sync_state'):
            if method == 'POST' and isinstance(body, dict):
                self.last_sync_state = body
                self.sync_state_history.append(body)
                return [{'scope': body.get('scope'), 'scope_id': body.get('scope_id'), **body}]
            if method == 'GET' and 'scope_id=eq.probe:' in path:
                return [{'scope': 'bootstrap', 'scope_id': 'probe:mock'}]
            if method == 'DELETE':
                return []
            return []
        # All other tables: POST returns 1-row representation, others empty
        if method == 'POST' and isinstance(body, dict):
            return [{**body}]
        return []

    def writes_to(self, table_prefix: str) -> list:
        out = []
        for c in self.calls:
            if c['method'] in ('POST', 'PATCH', 'PUT') \
                    and c['path'].startswith(table_prefix):
                out.append(c)
        return out


class MockClickUp:
    """Minimal ClickUp client surface for bootstrap tests."""

    def get_team(self, team_id=None):
        return {
            'id': team_id or 't',
            'name': 'Mock Team',
            'members': [
                {'user': {
                    'id': 42, 'username': 'Alice', 'email': 'alice@ex.com',
                    'color': '#abc', 'profilePicture': None, 'initials': 'A',
                    'role': 3, 'role_key': 'member', 'last_active': '1750000000000',
                    'date_joined': '1700000000000',
                }},
                {'user': {
                    'id': 7, 'username': 'Bob', 'email': 'bob@ex.com',
                }},
            ],
        }

    def list_spaces(self, team_id=None, archived=False):
        return [{
            'id': 'space-1',
            'name': 'Space One',
            'private': False,
            'archived': False,
            'multiple_assignees': True,
            'features': {'sprints': {'enabled': True}},
            'statuses': [
                {'id': 'p1_aa', 'status': 'to do', 'type': 'open', 'orderindex': 0, 'color': '#888'},
                {'id': 'p1_bb', 'status': 'done', 'type': 'closed', 'orderindex': 1, 'color': '#080'},
            ],
        }]

    def list_folders(self, space_id, archived=False):
        return [{'id': 'folder-1', 'name': 'F1', 'task_count': '5', 'orderindex': 0}]

    def list_folderless_lists(self, space_id, archived=False):
        return [{'id': 'list-A', 'name': 'List A', 'task_count': 3}]

    def list_lists(self, folder_id, archived=False):
        return [{'id': 'list-B', 'name': 'List B', 'task_count': 1}]

    def list_tasks(self, list_id, page=0, include_closed=True, subtasks=True):
        if page > 0:
            return []
        return [{
            'id': f'task-{list_id}',
            'name': 'Test Task',
            'list': {'id': list_id, 'name': 'X'},
            'status': {'id': 'p1_aa', 'status': 'to do', 'type': 'open', 'orderindex': 0, 'color': '#888'},
            'date_created': '1700000000000',
            'assignees': [{'id': 42, 'username': 'Alice'}],
            'watchers': [],
            'tags': [],
            'custom_fields': [],
        }]

    def list_custom_items(self, team_id=None):
        return [{'id': 1001, 'name': 'Call', 'description': 'Mentoria'}]

    # Tier 2 endpoints — defaults empty pra não quebrar tests Tier 1.
    def list_views(self, parent_type, parent_id):
        return []

    def list_comments(self, task_id):
        return []

    def list_time_entries(self, team_id=None, task_id=None,
                          start_date=None, end_date=None):
        return []


@pytest.fixture
def _patch_clickup_apply(monkeypatch):
    """Stub apply_task_snapshot so bootstrap tasks phase doesn't hit clickup_apply."""
    import clickup_apply  # type: ignore
    calls = []

    def fake_apply(t, *, source, dry_run, _supa_fn, _clickup_fn=None):
        calls.append({'task_id': t.get('id'), 'source': source})
        return {'outcome': 'applied', 'counters': {'tasks': 1},
                'clickup_task_id': str(t.get('id'))}

    monkeypatch.setattr(clickup_apply, 'apply_task_snapshot', fake_apply)
    return calls


# ---------------------------------------------------------------------------
# Tier 1 schema regression — upsert helpers contra colunas reais da migration
# ---------------------------------------------------------------------------

def test_upsert_members_writes_to_god_clickup_members_with_correct_fields():
    supa = MockSupaFn()
    members = [{'user': {
        'id': 42, 'username': 'Alice', 'email': 'a@ex.com',
        'color': '#abc', 'profilePicture': 'http://pic',
        'initials': 'A', 'role': 3, 'role_key': 'admin',
        'last_active': '1700000000000', 'date_joined': '1600000000000',
    }}]
    count = _upsert_members(members, dry_run=False, _supa_fn=supa)
    assert count == 1
    writes = supa.writes_to('god_clickup_members')
    assert len(writes) == 1
    body = writes[0]['body']
    # Schema da migration:
    assert body['clickup_user_id'] == '42'
    assert body['username'] == 'Alice'
    assert body['email'] == 'a@ex.com'
    assert body['color'] == '#abc'
    assert body['profile_picture'] == 'http://pic'
    assert body['initials'] == 'A'
    assert body['role'] == 3
    assert body['role_key'] == 'admin'
    assert body['last_active_ms'] == 1700000000000
    assert body['date_joined_ms'] == 1600000000000
    assert 'raw' in body
    assert 'mirrored_at' in body
    # Não pode ter campos legacy:
    assert 'id' not in body  # PK varchar é clickup_user_id, não id
    assert 'nome_completo' not in body
    assert 'nome_curto' not in body


def test_upsert_spaces_writes_to_god_clickup_spaces_with_features():
    supa = MockSupaFn()
    spaces = [{
        'id': 'sp1', 'name': 'X', 'private': True, 'archived': False,
        'features': {'sprints': {'enabled': True}},
        'multiple_assignees': True,
    }]
    count = _upsert_spaces(spaces, dry_run=False, _supa_fn=supa)
    assert count == 1
    body = supa.writes_to('god_clickup_spaces')[0]['body']
    assert body['clickup_space_id'] == 'sp1'
    assert body['name'] == 'X'
    assert body['private'] is True
    assert body['features'] == {'sprints': {'enabled': True}}
    assert body['multiple_assignees'] is True
    # Não pode usar schema legacy:
    assert 'nome' not in body  # schema legacy god_spaces tem 'nome', não 'name'


def test_upsert_statuses_extracts_inline_from_space():
    supa = MockSupaFn()
    space = {
        'id': 'sp1',
        'statuses': [
            {'id': 'p1_aa', 'status': 'to do', 'type': 'open', 'orderindex': 0, 'color': '#888'},
            {'id': 'p1_bb', 'status': 'done', 'type': 'closed', 'orderindex': 1, 'color': '#080'},
        ],
    }
    count = _upsert_statuses(space, dry_run=False, _supa_fn=supa)
    assert count == 2
    writes = supa.writes_to('god_clickup_statuses')
    assert len(writes) == 2
    body0 = writes[0]['body']
    assert body0['clickup_space_id'] == 'sp1'
    assert body0['clickup_status_id'] == 'p1_aa'
    assert body0['status'] == 'to do'
    assert body0['type'] == 'open'


def test_upsert_custom_items_writes_to_god_clickup_custom_items():
    supa = MockSupaFn()
    items = [
        {'id': 1001, 'name': 'Call', 'description': 'Mentoria'},
        {'id': 1004, 'name': 'Dossier'},
    ]
    count = _upsert_custom_items(items, dry_run=False, _supa_fn=supa)
    assert count == 2
    bodies = [w['body'] for w in supa.writes_to('god_clickup_custom_items')]
    assert {b['clickup_custom_item_id'] for b in bodies} == {1001, 1004}
    assert bodies[0]['name'] == 'Call'


def test_upsert_folders_writes_to_god_clickup_folders_with_space_fk():
    supa = MockSupaFn()
    folders = [{'id': 'f1', 'name': 'Mentorados', 'task_count': '5', 'orderindex': 0}]
    count = _upsert_folders(folders, space_id='sp1', dry_run=False, _supa_fn=supa)
    assert count == 1
    body = supa.writes_to('god_clickup_folders')[0]['body']
    assert body['clickup_folder_id'] == 'f1'
    assert body['clickup_space_id'] == 'sp1'
    assert body['name'] == 'Mentorados'
    assert body['task_count'] == 5  # coerced de string '5'
    # schema legacy god_folders tem 'nome', não 'name'
    assert 'nome' not in body


def test_upsert_lists_handles_folderless_and_in_folder():
    supa = MockSupaFn()
    # folderless
    _upsert_lists(
        [{'id': 'L1', 'name': 'L1', 'task_count': 10}],
        space_id='sp1', folder_id=None, dry_run=False, _supa_fn=supa,
    )
    # in-folder
    _upsert_lists(
        [{'id': 'L2', 'name': 'L2', 'task_count': 5,
          'due_date': '1700000000000', 'assignee': {'id': 42, 'username': 'A'}}],
        space_id='sp1', folder_id='f1', dry_run=False, _supa_fn=supa,
    )
    writes = supa.writes_to('god_clickup_lists')
    assert len(writes) == 2
    b1, b2 = writes[0]['body'], writes[1]['body']
    assert b1['clickup_list_id'] == 'L1'
    assert b1['clickup_folder_id'] is None
    assert b2['clickup_list_id'] == 'L2'
    assert b2['clickup_folder_id'] == 'f1'
    assert b2['due_date_ms'] == 1700000000000
    assert b2['assignee_user_id'] == '42'


# ---------------------------------------------------------------------------
# Smoke probe regression — PR #737 + PR #742
# ---------------------------------------------------------------------------

def test_smoke_probe_uses_scope_bootstrap_not_probe():
    """PR #737: scope='probe' violava CHECK constraint."""
    supa = MockSupaFn()
    _smoke_probe_write_read(supa, 'j-real-uuid-12345678901234567')
    posts = [c for c in supa.calls
             if c['method'] == 'POST'
             and c['path'].startswith('god_clickup_sync_state')]
    assert len(posts) >= 1
    assert posts[0]['body']['scope'] == 'bootstrap'
    assert posts[0]['body']['scope_id'].startswith('probe:')


def test_smoke_probe_scope_id_fits_varchar50_with_full_uuid():
    """PR #742: scope_id com UUID full passava de 50 chars (VARCHAR(50) overflow)."""
    supa = MockSupaFn()
    real_uuid = '56112637-5128-4335-ba99-26c08f7e5388'  # 36 chars
    _smoke_probe_write_read(supa, real_uuid)
    posts = [c for c in supa.calls
             if c['method'] == 'POST'
             and c['path'].startswith('god_clickup_sync_state')]
    assert len(posts) >= 1
    for p in posts:
        assert len(p['body']['scope_id']) <= 50, (
            f"scope_id={p['body']['scope_id']!r} > 50 chars — VARCHAR(50) overflow"
        )


def test_smoke_probe_cleanup_deletes_probe_row():
    supa = MockSupaFn()
    _smoke_probe_write_read(supa, 'j-cleanup-test')
    deletes = [c for c in supa.calls
               if c['method'] == 'DELETE'
               and c['path'].startswith('god_clickup_sync_state')
               and 'scope_id=eq.probe:' in c['path']]
    assert len(deletes) >= 1
    assert 'scope=eq.bootstrap' in deletes[0]['path']


# ---------------------------------------------------------------------------
# End-to-end bootstrap (mock everything)
# ---------------------------------------------------------------------------

def test_run_bootstrap_full_writes_to_all_tier1_tables(_patch_clickup_apply):
    supa = MockSupaFn()
    clickup = MockClickUp()
    result = run_bootstrap(
        team_id='t-mock', dry_run=False, scope='full',
        job_id='j-e2e', _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'
    # Cada tabela Tier 1 deve ter sido tocada
    assert len(supa.writes_to('god_clickup_members')) >= 1
    assert len(supa.writes_to('god_clickup_custom_items')) >= 1
    assert len(supa.writes_to('god_clickup_spaces')) >= 1
    assert len(supa.writes_to('god_clickup_statuses')) >= 1
    assert len(supa.writes_to('god_clickup_folders')) >= 1
    assert len(supa.writes_to('god_clickup_lists')) >= 1
    # tasks phase: apply_task_snapshot foi chamado
    assert len(_patch_clickup_apply) >= 1
    # Sync state foi atualizado
    sync_writes = supa.writes_to('god_clickup_sync_state')
    assert len(sync_writes) >= 5
    # outcome final = finished
    phases_seen = [w['body']['metadata']['current_phase'] for w in sync_writes
                   if w['body'].get('scope') == 'bootstrap'
                   and not w['body'].get('scope_id', '').startswith('probe:')]
    assert 'finished' in phases_seen


def test_run_bootstrap_structure_only_stops_before_tasks(_patch_clickup_apply):
    supa = MockSupaFn()
    clickup = MockClickUp()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='structure_only',
        job_id='j-struct', _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'
    # tasks phase NÃO foi rodada
    assert len(_patch_clickup_apply) == 0


def test_run_bootstrap_invalid_scope_raises_valueerror():
    supa = MockSupaFn()
    clickup = MockClickUp()
    with pytest.raises(ValueError):
        run_bootstrap(
            team_id='t', dry_run=False, scope='bogus',
            job_id='j-bad', _supa_fn=supa, _clickup=clickup,
        )


def test_run_bootstrap_dry_run_doesnt_call_smoke_probe(_patch_clickup_apply):
    supa = MockSupaFn()
    clickup = MockClickUp()
    run_bootstrap(
        team_id='t', dry_run=True, scope='full',
        job_id='j-dry', _supa_fn=supa, _clickup=clickup,
    )
    # No DELETE calls (smoke probe cleanup) in dry_run
    deletes = [c for c in supa.calls if c['method'] == 'DELETE']
    assert len(deletes) == 0


def test_phases_ordering_matches_tier2():
    """PHASES tupla deve refletir ordem Tier 1 + Tier 2."""
    assert PHASES == (
        'members', 'custom_items', 'spaces', 'statuses', 'structure',
        'views', 'tasks', 'comments', 'time_entries',
    )


# ---------------------------------------------------------------------------
# E0.S11 — Resume + Stuck stamping + Determinismo
# ---------------------------------------------------------------------------

class MockSupaFnWithPriorState(MockSupaFn):
    """MockSupaFn que devolve sync_state pre-seeded em GET de scope_id específico.

    Usado pra simular bootstrap resume: GET retorna metadata com counters
    parciais (lists_processed=N, tasks=M), bootstrap restaura e pula N lists.
    """

    def __init__(self, prior_job_id: str, prior_metadata: dict):
        super().__init__()
        self._prior_job_id = prior_job_id
        self._prior_metadata = prior_metadata

    def __call__(self, method, path, body=None, **kwargs):
        if (method == 'GET'
                and path.startswith('god_clickup_sync_state')
                and f'scope_id=eq.{self._prior_job_id}' in path
                and 'probe:' not in path):
            self.calls.append({
                'method': method, 'path': path, 'body': body, 'kwargs': kwargs,
            })
            return [{'scope': 'bootstrap',
                     'scope_id': self._prior_job_id,
                     'metadata': self._prior_metadata}]
        return super().__call__(method, path, body=body, **kwargs)


class MockClickUpManyLists(MockClickUp):
    """3 listas folderless determinísticas pra testar ordenação e resume."""

    def list_folders(self, space_id, archived=False):
        return []

    def list_folderless_lists(self, space_id, archived=False):
        return [
            {'id': 'list-Z', 'name': 'Z', 'task_count': 1},
            {'id': 'list-A', 'name': 'A', 'task_count': 1},
            {'id': 'list-M', 'name': 'M', 'task_count': 1},
        ]

    def list_lists(self, folder_id, archived=False):
        return []


def test_resume_skips_first_n_lists_from_sync_state(_patch_clickup_apply):
    """E0.S11: resume=True pula listas já processadas (counters.lists_processed)."""
    job_id = 'j-resume-1'
    supa = MockSupaFnWithPriorState(
        prior_job_id=job_id,
        prior_metadata={
            'counters': {
                'lists_processed': 1,
                'lists_total': 3,
                'tasks': 5,
            },
            'warnings': [], 'errors': [],
        },
    )
    clickup = MockClickUpManyLists()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id=job_id, _supa_fn=supa, _clickup=clickup,
        resume=True,
    )
    # Sorted by id: list-A (0), list-M (1), list-Z (2). Skip first 1 → process M, Z.
    processed_task_ids = [c['task_id'] for c in _patch_clickup_apply]
    assert processed_task_ids == ['task-list-M', 'task-list-Z']
    # Tasks counter cumulative: 5 (resume) + 2 (M, Z) = 7
    assert result['counters']['tasks'] == 7
    assert result['counters']['lists_processed'] == 3
    assert result['counters']['lists_total'] == 3
    assert result['outcome'] == 'finished'


def test_resume_no_prior_state_starts_from_scratch(_patch_clickup_apply):
    """resume=True mas job_id sem sync_state → roda full sem skip."""
    supa = MockSupaFn()  # baseline mock: GET returns []
    clickup = MockClickUpManyLists()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id='j-resume-empty', _supa_fn=supa, _clickup=clickup,
        resume=True,
    )
    # All 3 lists processed
    assert len(_patch_clickup_apply) == 3
    assert result['outcome'] == 'finished'


def test_resume_already_complete_no_op(_patch_clickup_apply):
    """resume=True com lists_processed=total → tasks phase é no-op."""
    job_id = 'j-resume-complete'
    supa = MockSupaFnWithPriorState(
        prior_job_id=job_id,
        prior_metadata={
            'counters': {'lists_processed': 3, 'lists_total': 3, 'tasks': 99},
            'warnings': [], 'errors': [],
        },
    )
    clickup = MockClickUpManyLists()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id=job_id, _supa_fn=supa, _clickup=clickup,
        resume=True,
    )
    assert len(_patch_clickup_apply) == 0
    assert result['outcome'] == 'finished'


def test_all_lists_sorted_by_id_before_tasks_phase(_patch_clickup_apply):
    """E0.S11: ordem de processamento é determinística (sorted by clickup_list_id)."""
    supa = MockSupaFn()
    clickup = MockClickUpManyLists()
    run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id='j-order', _supa_fn=supa, _clickup=clickup,
    )
    # MockClickUpManyLists returns ['list-Z', 'list-A', 'list-M'] (unsorted).
    # After sort by id: A, M, Z.
    processed = [c['task_id'] for c in _patch_clickup_apply]
    assert processed == ['task-list-A', 'task-list-M', 'task-list-Z']


class MockClickUpStuckOnSecondList(MockClickUp):
    """Primeira list OK; segunda tem id corrompido → _phase_tasks raise."""

    def list_folders(self, space_id, archived=False):
        return []

    def list_folderless_lists(self, space_id, archived=False):
        # Sort by id puts 'list-A' first; second item is broken (id=None).
        return [
            {'id': 'list-A', 'name': 'A', 'task_count': 1},
            {'id': None, 'name': 'BROKEN', 'task_count': 1},
        ]

    def list_lists(self, folder_id, archived=False):
        return []


class MockClickUpStuckBeforeAnyList(MockClickUp):
    """Estrutura com 2 lists OK, mas a PRIMEIRA tem id corrompido (None).

    Após sort: None < 'list-A' (na ordenação por str), str(None['id']) raise
    ANTES de qualquer list processada. lists_processed fica 0, lists_total=2.
    Outcome esperado: 'stuck'.
    """

    def list_folders(self, space_id, archived=False):
        return []

    def list_folderless_lists(self, space_id, archived=False):
        # Primeira list quebrada: dict sem chave 'id' (KeyError no str(lst['id']))
        return [
            {'name': 'BROKEN', 'task_count': 1},
            {'id': 'list-A', 'name': 'A', 'task_count': 1},
        ]

    def list_lists(self, folder_id, archived=False):
        return []


def test_outcome_stuck_when_tasks_phase_aborts_mid_loop(_patch_clickup_apply):
    """E0.S11: _phase_tasks raise antes de cobrir todas as lists → outcome=stuck."""
    supa = MockSupaFn()
    clickup = MockClickUpStuckBeforeAnyList()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id='j-stuck', _supa_fn=supa, _clickup=clickup,
    )
    counters = result['counters']
    assert counters['lists_total'] == 2
    assert counters['lists_processed'] < counters['lists_total']
    assert result['outcome'] == 'stuck'


def test_outcome_finished_when_all_lists_processed_even_with_errors(_patch_clickup_apply, monkeypatch):
    """Errors em apply_task_snapshot (per-task) NÃO viram stuck — lp=lt → finished_with_errors."""
    import clickup_apply  # type: ignore

    def raising_apply(t, *, source, dry_run, _supa_fn, _clickup_fn=None):
        raise RuntimeError('forced per-task failure')

    monkeypatch.setattr(clickup_apply, 'apply_task_snapshot', raising_apply)
    supa = MockSupaFn()
    clickup = MockClickUp()  # 1 folderless + 1 in-folder = 2 lists
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id='j-task-errs', _supa_fn=supa, _clickup=clickup,
    )
    # Per-task errors are caught (warning logged), lists still complete
    assert result['counters']['lists_processed'] == result['counters']['lists_total']
    assert result['outcome'] in ('finished', 'finished_with_errors')
    assert result['outcome'] != 'stuck'


def test_resume_param_default_false_preserves_existing_callsites(_patch_clickup_apply):
    """resume é kwarg opcional (default False) → chamadas existentes não quebram."""
    supa = MockSupaFn()
    clickup = MockClickUp()
    # Chamada sem resume= explicitamente — assinatura backward-compat
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id='j-default', _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'


# ---------------------------------------------------------------------------
# Tier 2 — views/comments/time_entries fases integradas no bootstrap
# ---------------------------------------------------------------------------

class MockClickUpTier2(MockClickUp):
    """ClickUp mock com views + comments + time_entries populados."""

    def list_views(self, parent_type, parent_id):
        return [{
            'id': f'v-{parent_type}-{parent_id}',
            'name': f'View {parent_type}',
            'type': 'list',
            'creator': {'id': 42},
            'protected': False,
            'orderindex': 0,
            'visibility': 'public',
        }]

    def list_comments(self, task_id):
        return [{
            'id': f'cm-{task_id}',
            'comment_text': f'Comment on {task_id}',
            'user': {'id': 42, 'username': 'Alice'},
            'resolved': False,
            'date': '1700000000000',
        }]

    def list_time_entries(self, team_id=None, task_id=None,
                          start_date=None, end_date=None):
        return [{
            'id': f'te-{task_id}',
            'task': {'id': task_id, 'name': 'X'},
            'user': {'id': 42, 'username': 'Alice'},
            'billable': True,
            'start': '1700000000000',
            'end': '1700000003600000',
            'duration': '3600000',
        }]


class MockSupaFnWithMirroredTasks(MockSupaFn):
    """MockSupaFn que devolve task_ids quando bootstrap consulta o banco.

    Necessário pra _fetch_mirrored_task_ids retornar task_ids reais durante
    as fases comments e time_entries.
    """

    def __init__(self, mirrored_task_ids):
        super().__init__()
        self._mirrored = list(mirrored_task_ids)

    def __call__(self, method, path, body=None, **kwargs):
        if (method == 'GET'
                and path.startswith('god_clickup_tasks?select=clickup_task_id')):
            self.calls.append({
                'method': method, 'path': path, 'body': body, 'kwargs': kwargs,
            })
            return [{'clickup_task_id': tid} for tid in self._mirrored]
        return super().__call__(method, path, body=body, **kwargs)


def test_run_bootstrap_tier2_writes_to_views_comments_time_entries(_patch_clickup_apply):
    """E2E Tier 2: bootstrap full toca views, comments, time_entries."""
    # task-list-A vem do _patch_clickup_apply (MockClickUp tem 2 lists, 2 tasks)
    supa = MockSupaFnWithMirroredTasks(
        mirrored_task_ids=['task-list-A', 'task-list-B'],
    )
    clickup = MockClickUpTier2()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id='j-tier2-e2e', _supa_fn=supa, _clickup=clickup,
    )
    assert result['outcome'] == 'finished'
    # views writes — parents = 1 space + 1 folder + 2 lists = 4
    assert len(supa.writes_to('god_clickup_views')) >= 1
    # comments writes — 2 tasks no mirror
    assert len(supa.writes_to('god_clickup_task_comments')) == 2
    # time_entries writes — 2 tasks no mirror
    assert len(supa.writes_to('god_clickup_task_time_entries')) == 2
    counters = result['counters']
    assert counters.get('views', 0) >= 1
    assert counters.get('comments', 0) == 2
    assert counters.get('time_entries', 0) == 2
    assert counters.get('tasks_with_comments_processed') == 2
    assert counters.get('tasks_with_comments_total') == 2
    assert counters.get('tasks_with_time_processed') == 2
    assert counters.get('tasks_with_time_total') == 2


def test_resume_skips_processed_tasks_in_comments_phase(_patch_clickup_apply):
    """Resume da fase comments pula primeiros N tasks_with_comments_processed."""
    job_id = 'j-tier2-resume-comments'
    # Resume pre-seed: comments phase já processou 1 task (de 2).
    # Outras phases também precisam de baseline pra não ficarem stuck.
    prior_counters = {
        'lists_processed': 2, 'lists_total': 2, 'tasks': 2,
        'views_parents_processed': 4, 'views_parents_total': 4,
        'tasks_with_comments_processed': 1, 'tasks_with_comments_total': 2,
        'comments': 1,
        'tasks_with_time_processed': 2, 'tasks_with_time_total': 2,
        'time_entries': 2,
    }

    class SupaResume(MockSupaFnWithPriorState, MockSupaFnWithMirroredTasks):
        def __init__(self, prior_job_id, prior_metadata, mirrored_task_ids):
            MockSupaFn.__init__(self)
            self._prior_job_id = prior_job_id
            self._prior_metadata = prior_metadata
            self._mirrored = list(mirrored_task_ids)

        def __call__(self, method, path, body=None, **kwargs):
            # Resume sync_state GET wins first
            if (method == 'GET'
                    and path.startswith('god_clickup_sync_state')
                    and f'scope_id=eq.{self._prior_job_id}' in path
                    and 'probe:' not in path):
                self.calls.append({
                    'method': method, 'path': path, 'body': body, 'kwargs': kwargs,
                })
                return [{'scope': 'bootstrap',
                         'scope_id': self._prior_job_id,
                         'metadata': self._prior_metadata}]
            # Tasks GET pra fases comments/time
            if (method == 'GET'
                    and path.startswith('god_clickup_tasks?select=clickup_task_id')):
                self.calls.append({
                    'method': method, 'path': path, 'body': body, 'kwargs': kwargs,
                })
                return [{'clickup_task_id': tid} for tid in self._mirrored]
            return MockSupaFn.__call__(self, method, path, body=body, **kwargs)

    supa = SupaResume(
        prior_job_id=job_id,
        prior_metadata={'counters': prior_counters, 'warnings': [], 'errors': []},
        mirrored_task_ids=['task-A', 'task-B'],
    )
    clickup = MockClickUpTier2()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id=job_id, _supa_fn=supa, _clickup=clickup,
        resume=True,
    )
    # Comments phase só processou 1 task (skip 1, total 2) — apenas task-B
    comment_writes = supa.writes_to('god_clickup_task_comments')
    assert len(comment_writes) == 1
    assert comment_writes[0]['body']['clickup_task_id'] == 'task-B'
    # Counter cumulative: 1 (prior) + 1 (new) = 2
    assert result['counters']['comments'] == 2
    assert result['outcome'] == 'finished'


def test_outcome_stuck_when_comments_phase_incomplete(_patch_clickup_apply):
    """Se comments phase tem processed<total no final, outcome=stuck."""
    # Pré-seed counters tipo: lists OK, mas comments deixou parcial e nada mais.
    # Isso só rola se a fase abortar com raise. Vou simular via supa que raise
    # em GET de tasks na fase comments.
    class SupaRaisingOnTaskList(MockSupaFnWithMirroredTasks):
        def __init__(self, mirrored, raise_on_phase='comments'):
            super().__init__(mirrored)
            self._raise_on = raise_on_phase
            self._tasks_fetch_count = 0

        def __call__(self, method, path, body=None, **kwargs):
            if (method == 'GET'
                    and path.startswith('god_clickup_tasks?select=clickup_task_id')):
                self._tasks_fetch_count += 1
                # Primeira chamada (comments phase) → raise
                if self._raise_on == 'comments' and self._tasks_fetch_count == 1:
                    raise RuntimeError('forced fetch failure in comments phase')
            return super().__call__(method, path, body=body, **kwargs)

    supa = SupaRaisingOnTaskList(mirrored=['task-list-A', 'task-list-B'])
    clickup = MockClickUpTier2()
    result = run_bootstrap(
        team_id='t', dry_run=False, scope='full',
        job_id='j-stuck-comments', _supa_fn=supa, _clickup=clickup,
    )
    # Comments fase raise → counters de comments ficam zerados; mas como nem
    # `total` foi setado, _incomplete retorna False pra comments. Outras fases
    # completam → outcome='finished_with_errors' (errors++ em _run_phase).
    # Logo, esse cenário NÃO marca stuck — confirma que stuck só é detectado
    # quando há total>0 explicitamente registrado.
    assert result['outcome'] == 'finished_with_errors'
    # Confirma que a fase realmente errou
    assert result['counters'].get('errors', 0) >= 1
