"""
Tests pra clickup_apply (Tier 1 refatorado 2026-05-29).

Cobre:
- apply_task_snapshot escreve em god_clickup_tasks com schema correto
- Assignees por role (assignee/watcher/group_assignee) — DELETE+INSERT pattern
- Tags catalog + relations via nome
- Validação de source e payload
- Idempotência (re-aplicar mesmo payload produz mesmo final state)
"""

from __future__ import annotations

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from clickup_apply import (  # noqa: E402
    apply_comments,
    apply_task_snapshot,
    apply_time_entries,
    apply_views,
)


class MockSupa:
    def __init__(self):
        self.calls: list = []

    def __call__(self, method, path, body=None, **kwargs):
        self.calls.append({'method': method, 'path': path, 'body': body})
        if method == 'POST' and isinstance(body, dict):
            return [{**body}]
        return []

    def writes_to(self, prefix: str) -> list:
        return [c for c in self.calls
                if c['method'] in ('POST', 'PATCH', 'PUT')
                and c['path'].startswith(prefix)]

    def deletes_to(self, prefix: str) -> list:
        return [c for c in self.calls
                if c['method'] == 'DELETE' and c['path'].startswith(prefix)]


def _sample_task(task_id='task-1'):
    return {
        'id': task_id,
        'name': 'Test Task',
        'description': 'Body',
        'text_content': 'Body',
        'list': {'id': 'list-1', 'name': 'L1'},
        'status': {'id': 'p1_aa', 'status': 'to do', 'type': 'open',
                   'orderindex': 0, 'color': '#888'},
        'priority': {'id': '2', 'priority': 'high', 'color': '#f00'},
        'creator': {'id': 42, 'username': 'Alice'},
        'parent': None,
        'top_level_parent': None,
        'custom_item_id': 1001,
        'date_created': '1700000000000',
        'date_updated': '1700000001000',
        'date_closed': None,
        'due_date': '1710000000000',
        'time_estimate': 3600000,
        'time_spent': 1800000,
        'points': 5,
        'archived': False,
        'url': 'https://app.clickup.com/t/task-1',
        'permission_level': 'create',
        'assignees': [{'id': 42, 'username': 'Alice'},
                      {'id': 7, 'username': 'Bob'}],
        'watchers': [{'id': 42, 'username': 'Alice'}],
        'group_assignees': [],
        'tags': [
            {'name': 'urgent', 'tag_fg': '#fff', 'tag_bg': '#f00'},
            {'name': 'review', 'tag_fg': '#000', 'tag_bg': '#fff'},
        ],
        'custom_fields': [{'id': 'cf1', 'name': 'Score', 'type': 'number', 'value': 9}],
        'sharing': None,
    }


def test_apply_invalid_source_raises():
    supa = MockSupa()
    with pytest.raises(ValueError):
        apply_task_snapshot(_sample_task(), source='bogus', _supa_fn=supa)


def test_apply_no_supa_fn_raises():
    with pytest.raises(RuntimeError):
        apply_task_snapshot(_sample_task(), source='bootstrap', _supa_fn=None)


def test_apply_missing_id_raises():
    supa = MockSupa()
    with pytest.raises(ValueError):
        apply_task_snapshot({'name': 'no id'}, source='bootstrap', _supa_fn=supa)


def test_apply_writes_to_god_clickup_tasks_with_correct_schema():
    supa = MockSupa()
    res = apply_task_snapshot(_sample_task(), source='bootstrap', _supa_fn=supa)
    assert res['outcome'] == 'applied'
    task_writes = supa.writes_to('god_clickup_tasks')
    assert len(task_writes) == 1
    body = task_writes[0]['body']
    assert body['clickup_task_id'] == 'task-1'
    assert body['clickup_list_id'] == 'list-1'
    assert body['name'] == 'Test Task'
    assert body['status']['id'] == 'p1_aa'
    assert body['status_id'] == 'p1_aa'
    assert body['priority']['priority'] == 'high'
    assert body['creator_user_id'] == '42'
    assert body['clickup_custom_item_id'] == 1001
    assert body['date_created_ms'] == 1700000000000
    assert body['due_date_ms'] == 1710000000000
    assert body['time_estimate_ms'] == 3600000
    assert body['points'] == 5
    assert body['archived'] is False
    assert body['custom_fields'][0]['id'] == 'cf1'
    assert 'raw' in body
    assert 'mirrored_at' in body
    # Nada de schema legacy pt-BR:
    assert 'nome' not in body
    assert 'titulo' not in body


def test_apply_writes_assignees_with_role_flag():
    supa = MockSupa()
    apply_task_snapshot(_sample_task(), source='bootstrap', _supa_fn=supa)
    assert len(supa.deletes_to('god_clickup_task_assignees')) >= 1
    assignee_writes = supa.writes_to('god_clickup_task_assignees')
    assert len(assignee_writes) == 3  # 2 assignees + 1 watcher
    roles = {w['body']['role'] for w in assignee_writes}
    assert 'assignee' in roles
    assert 'watcher' in roles
    user_ids = {w['body']['clickup_user_id'] for w in assignee_writes}
    assert {'42', '7'} <= user_ids


def test_apply_writes_tag_catalog_and_relations():
    supa = MockSupa()
    apply_task_snapshot(_sample_task(), source='bootstrap', _supa_fn=supa)
    catalog = supa.writes_to('god_clickup_tags')
    assert {c['body']['name'] for c in catalog} == {'urgent', 'review'}
    rels = supa.writes_to('god_clickup_task_tags')
    assert len(rels) == 2
    assert all(r['body']['clickup_task_id'] == 'task-1' for r in rels)
    assert {r['body']['tag_name'] for r in rels} == {'urgent', 'review'}


def test_apply_dry_run_does_not_write():
    supa = MockSupa()
    apply_task_snapshot(_sample_task(), source='bootstrap', dry_run=True, _supa_fn=supa)
    assert len(supa.writes_to('god_clickup_tasks')) == 0
    assert len(supa.writes_to('god_clickup_task_assignees')) == 0
    assert len(supa.writes_to('god_clickup_tags')) == 0


def test_apply_idempotent_three_consecutive_runs():
    """Mesmo payload aplicado 3x deve produzir mesmo final state."""
    payloads = []
    for _ in range(3):
        supa = MockSupa()
        apply_task_snapshot(_sample_task(), source='bootstrap', _supa_fn=supa)
        payloads.append({
            'tasks': len(supa.writes_to('god_clickup_tasks')),
            'assignees': len(supa.writes_to('god_clickup_task_assignees')),
            'tag_relations': len(supa.writes_to('god_clickup_task_tags')),
        })
    assert payloads[0] == payloads[1] == payloads[2]
    assert payloads[0]['tasks'] == 1
    assert payloads[0]['assignees'] == 3
    assert payloads[0]['tag_relations'] == 2


def test_apply_webhook_source_sets_webhook_version():
    supa = MockSupa()
    apply_task_snapshot(_sample_task(), source='webhook', _supa_fn=supa)
    body = supa.writes_to('god_clickup_tasks')[0]['body']
    assert body.get('webhook_version') == 1


def test_apply_bootstrap_source_does_not_set_webhook_version():
    supa = MockSupa()
    apply_task_snapshot(_sample_task(), source='bootstrap', _supa_fn=supa)
    body = supa.writes_to('god_clickup_tasks')[0]['body']
    assert 'webhook_version' not in body


def test_apply_missing_list_raises():
    supa = MockSupa()
    t = _sample_task()
    t.pop('list')
    with pytest.raises(ValueError):
        apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)


def test_apply_task_with_no_tags_or_assignees():
    supa = MockSupa()
    t = _sample_task()
    t['assignees'] = []
    t['watchers'] = []
    t['tags'] = []
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['outcome'] == 'applied'
    assert len(supa.writes_to('god_clickup_tasks')) == 1
    assert len(supa.writes_to('god_clickup_task_assignees')) == 0
    assert len(supa.writes_to('god_clickup_task_tags')) == 0


# ---------------------------------------------------------------------------
# Tier 2 — attachments inline em task.attachments[]
# ---------------------------------------------------------------------------

def test_apply_task_with_attachments_writes_to_god_clickup_task_attachments():
    supa = MockSupa()
    t = _sample_task()
    t['attachments'] = [{
        'id': 'att-1', 'title': 'doc.pdf', 'extension': 'pdf',
        'url': 'https://x/doc.pdf', 'url_w_query': 'https://x/doc.pdf?sig=abc',
        'size': '12345', 'mimetype': 'application/pdf',
        'date': '1700000000000', 'is_folder': False,
        'user': {'id': 42, 'username': 'Alice'},
        'thumbnail_small': 'https://x/sm.jpg',
    }]
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['attachments'] == 1
    writes = supa.writes_to('god_clickup_task_attachments')
    assert len(writes) == 1
    body = writes[0]['body']
    assert body['clickup_attachment_id'] == 'att-1'
    assert body['clickup_task_id'] == 'task-1'
    assert body['title'] == 'doc.pdf'
    assert body['extension'] == 'pdf'
    assert body['size'] == 12345
    assert body['mimetype'] == 'application/pdf'
    assert body['uploaded_by_user_id'] == '42'
    assert body['is_folder'] is False
    assert 'raw' in body
    # DELETE+INSERT pattern: DELETE precedeu o INSERT
    assert len(supa.deletes_to('god_clickup_task_attachments')) == 1


def test_apply_task_attachments_idempotent_delete_first():
    supa = MockSupa()
    t = _sample_task()
    t['attachments'] = [
        {'id': 'a1', 'title': 'a.pdf', 'url': 'u', 'size': 1},
        {'id': 'a2', 'title': 'b.pdf', 'url': 'u', 'size': 2},
    ]
    apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    # 2x: cada apply começa com DELETE.
    apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    deletes = supa.deletes_to('god_clickup_task_attachments')
    inserts = supa.writes_to('god_clickup_task_attachments')
    assert len(deletes) == 2
    assert len(inserts) == 4  # 2 attachments × 2 runs


# ---------------------------------------------------------------------------
# Tier 2 — checklists + items inline em task.checklists[]
# ---------------------------------------------------------------------------

def test_apply_task_with_checklists_and_items():
    supa = MockSupa()
    t = _sample_task()
    t['checklists'] = [{
        'id': 'cl-1', 'name': 'Steps', 'orderindex': 0,
        'creator': {'id': 42},
        'resolved': '1', 'unresolved': '2',
        'date_created': '1700000000000',
        'items': [
            {'id': 'it-1', 'name': 'Step 1', 'resolved': True,
             'orderindex': 0, 'assignee': {'id': 42},
             'date_created': '1700000000000'},
            {'id': 'it-2', 'name': 'Step 2', 'resolved': False,
             'orderindex': 1, 'parent': 'it-1'},
            {'id': 'it-3', 'name': 'Step 3', 'resolved': False,
             'orderindex': 2},
        ],
    }]
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['checklists'] == 1
    assert res['counters']['checklist_items'] == 3
    cl_writes = supa.writes_to('god_clickup_task_checklists')
    assert len(cl_writes) == 1
    cl_body = cl_writes[0]['body']
    assert cl_body['clickup_checklist_id'] == 'cl-1'
    assert cl_body['clickup_task_id'] == 'task-1'
    assert cl_body['name'] == 'Steps'
    assert cl_body['creator_user_id'] == '42'
    assert cl_body['resolved_count'] == 1
    assert cl_body['unresolved_count'] == 2

    item_writes = supa.writes_to('god_clickup_task_checklist_items')
    assert len(item_writes) == 3
    bodies = {w['body']['clickup_checklist_item_id']: w['body'] for w in item_writes}
    assert bodies['it-1']['name'] == 'Step 1'
    assert bodies['it-1']['resolved'] is True
    assert bodies['it-1']['assignee_user_id'] == '42'
    assert bodies['it-2']['parent_item_id'] == 'it-1'
    assert bodies['it-3'].get('assignee_user_id') is None
    # Parent FK encadeada: items referenciam checklist_id
    assert bodies['it-1']['clickup_checklist_id'] == 'cl-1'


def test_apply_task_no_checklists_no_writes():
    supa = MockSupa()
    t = _sample_task()
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['checklists'] == 0
    assert res['counters']['checklist_items'] == 0
    assert len(supa.writes_to('god_clickup_task_checklists')) == 0
    assert len(supa.writes_to('god_clickup_task_checklist_items')) == 0


# ---------------------------------------------------------------------------
# Tier 2 — apply_comments (standalone)
# ---------------------------------------------------------------------------

def test_apply_comments_writes_to_god_clickup_task_comments():
    supa = MockSupa()
    comments = [{
        'id': 'cm-1',
        'comment_text': 'Hello',
        'user': {'id': 42, 'username': 'Alice'},
        'resolved': False,
        'date': '1700000000000',
        'reactions': [],
    }]
    res = apply_comments('task-1', comments, source='bootstrap', _supa_fn=supa)
    assert res['counters']['comments'] == 1
    writes = supa.writes_to('god_clickup_task_comments')
    assert len(writes) == 1
    body = writes[0]['body']
    assert body['clickup_comment_id'] == 'cm-1'
    assert body['clickup_task_id'] == 'task-1'
    assert body['comment_text'] == 'Hello'
    assert body['user_id'] == '42'
    assert body['resolved'] is False
    assert body['date_ms'] == 1700000000000


def test_apply_comments_fragments_concatenated():
    """ClickUp pode mandar comment_text=None + comment[] como array de fragments."""
    supa = MockSupa()
    comments = [{
        'id': 'cm-1',
        'comment': [
            {'text': 'Hello '},
            {'text': 'world'},
        ],
        'user': {'id': 42},
        'date': '1700000000000',
    }]
    apply_comments('task-1', comments, source='bootstrap', _supa_fn=supa)
    body = supa.writes_to('god_clickup_task_comments')[0]['body']
    assert body['comment_text'] == 'Hello world'


def test_apply_comments_invalid_source_raises():
    supa = MockSupa()
    with pytest.raises(ValueError):
        apply_comments('task-1', [], source='bogus', _supa_fn=supa)


# ---------------------------------------------------------------------------
# Tier 2 — apply_time_entries (standalone)
# ---------------------------------------------------------------------------

def test_apply_time_entries_writes_to_god_clickup_task_time_entries():
    supa = MockSupa()
    entries = [{
        'id': 'te-1',
        'task': {'id': 'task-1', 'name': 'X'},
        'user': {'id': 42, 'username': 'Alice'},
        'billable': True,
        'start': '1700000000000',
        'end': '1700000003600000',
        'duration': '3600000',
        'description': 'work',
        'source': 'clickup',
        'at': '1700000003600000',
        'tags': [],
    }]
    res = apply_time_entries(entries, source='bootstrap', _supa_fn=supa)
    assert res['counters']['time_entries'] == 1
    body = supa.writes_to('god_clickup_task_time_entries')[0]['body']
    assert body['clickup_time_entry_id'] == 'te-1'
    assert body['clickup_task_id'] == 'task-1'
    assert body['user_id'] == '42'
    assert body['billable'] is True
    assert body['start_ms'] == 1700000000000
    assert body['duration_ms'] == 3600000


def test_apply_time_entries_skips_entries_without_task():
    """Entries que não tem task embedded são puladas (skipped_no_task counter)."""
    supa = MockSupa()
    entries = [
        {'id': 'te-1'},  # nenhuma task ref
        {'id': 'te-2', 'task': {'id': 'task-2'},
         'start': '1700000000000', 'duration': '1000'},
    ]
    res = apply_time_entries(entries, source='bootstrap', _supa_fn=supa)
    assert res['counters']['time_entries'] == 1
    assert res['counters']['skipped_no_task'] == 1
    assert len(supa.writes_to('god_clickup_task_time_entries')) == 1


# ---------------------------------------------------------------------------
# Tier 2 — apply_views
# ---------------------------------------------------------------------------

def test_apply_views_with_space_parent():
    supa = MockSupa()
    views = [
        {'id': 'v-1', 'name': 'All', 'type': 'list',
         'creator': {'id': 42}, 'protected': False,
         'orderindex': 0, 'visibility': 'public'},
    ]
    count = apply_views(views, parent_type='space', parent_id='sp1', _supa_fn=supa)
    assert count == 1
    body = supa.writes_to('god_clickup_views')[0]['body']
    assert body['clickup_view_id'] == 'v-1'
    assert body['parent_type'] == 'space'
    assert body['clickup_space_id'] == 'sp1'
    assert body['clickup_folder_id'] is None
    assert body['clickup_list_id'] is None
    assert body['creator_user_id'] == '42'


def test_apply_views_with_list_parent():
    supa = MockSupa()
    apply_views(
        [{'id': 'v-2', 'name': 'Board', 'type': 'board'}],
        parent_type='list', parent_id='L1', _supa_fn=supa,
    )
    body = supa.writes_to('god_clickup_views')[0]['body']
    assert body['parent_type'] == 'list'
    assert body['clickup_list_id'] == 'L1'
    assert body['clickup_space_id'] is None


def test_apply_views_invalid_parent_raises():
    supa = MockSupa()
    with pytest.raises(ValueError):
        apply_views([], parent_type='bogus', parent_id='x', _supa_fn=supa)


# ---------------------------------------------------------------------------
# Tier 3 — dependencies inline em task.dependencies[]
# ---------------------------------------------------------------------------

def test_apply_task_with_dependencies_writes_to_god_clickup_task_dependencies():
    supa = MockSupa()
    t = _sample_task()
    t['dependencies'] = [
        {'task_id': 'task-1', 'depends_on': 'task-X', 'type': 0,
         'userid': 42, 'workspace_id': 'wks-1',
         'date_created': '1700000000000'},
        {'task_id': 'task-1', 'depends_on': 'task-Y', 'type': 1,
         'userid': 7, 'workspace_id': 'wks-1',
         'date_created': '1700000001000'},
    ]
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['dependencies'] == 2
    writes = supa.writes_to('god_clickup_task_dependencies')
    assert len(writes) == 2
    bodies = {(w['body']['depends_on_task_id'], w['body']['dependency_type'])
              for w in writes}
    assert ('task-X', 0) in bodies
    assert ('task-Y', 1) in bodies
    body0 = writes[0]['body']
    assert body0['clickup_task_id'] == 'task-1'
    assert body0['user_id'] == '42'
    assert body0['workspace_id'] == 'wks-1'
    assert body0['date_created_ms'] == 1700000000000
    # DELETE precedeu o INSERT (idempotência)
    assert len(supa.deletes_to('god_clickup_task_dependencies')) == 1


def test_apply_task_dependencies_invalid_type_skipped():
    """Dependencies com type != 0|1 (check constraint) são puladas."""
    supa = MockSupa()
    t = _sample_task()
    t['dependencies'] = [
        {'task_id': 'task-1', 'depends_on': 'task-X', 'type': 0},
        {'task_id': 'task-1', 'depends_on': 'task-Y', 'type': 99},  # invalid
        {'task_id': 'task-1', 'depends_on': None, 'type': 0},  # missing depends_on
    ]
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['dependencies'] == 1
    assert len(supa.writes_to('god_clickup_task_dependencies')) == 1


def test_apply_task_no_dependencies_only_delete():
    """Task sem dependencies: ainda faz DELETE (limpa estado anterior)."""
    supa = MockSupa()
    t = _sample_task()
    apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert len(supa.writes_to('god_clickup_task_dependencies')) == 0
    assert len(supa.deletes_to('god_clickup_task_dependencies')) == 1


# ---------------------------------------------------------------------------
# Tier 3 — linked_tasks inline em task.linked_tasks[]
# ---------------------------------------------------------------------------

def test_apply_task_with_linked_tasks_writes_correct_schema():
    supa = MockSupa()
    t = _sample_task()
    t['linked_tasks'] = [
        {'task_id': 'task-B', 'link_id': 'link-1',
         'userid': 42, 'workspace_id': 'wks-1',
         'date_created': '1700000000000'},
        {'task_id': 'task-C', 'link_id': 'link-2',
         'userid': 7, 'date_created': '1700000001000'},
    ]
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['linked_tasks'] == 2
    writes = supa.writes_to('god_clickup_task_linked_tasks')
    bodies = {w['body']['linked_to_task_id']: w['body'] for w in writes}
    assert bodies['task-B']['link_id'] == 'link-1'
    assert bodies['task-B']['clickup_task_id'] == 'task-1'
    assert bodies['task-B']['user_id'] == '42'
    assert bodies['task-B']['workspace_id'] == 'wks-1'
    assert bodies['task-C']['workspace_id'] is None
    assert len(supa.deletes_to('god_clickup_task_linked_tasks')) == 1


# ---------------------------------------------------------------------------
# Tier 3 — sharing single-row em task.sharing
# ---------------------------------------------------------------------------

def test_apply_task_with_sharing_writes_to_god_clickup_task_sharing():
    supa = MockSupa()
    t = _sample_task()
    t['sharing'] = {
        'public': True,
        'public_share_expires_on': '1800000000000',
        'public_fields': ['name', 'status', 'assignees'],
        'token': 'abc-secret-token',
        'seo_optimized': False,
    }
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['sharing_synced'] == 1
    writes = supa.writes_to('god_clickup_task_sharing')
    assert len(writes) == 1
    body = writes[0]['body']
    assert body['clickup_task_id'] == 'task-1'
    assert body['public'] is True
    assert body['public_share_expires_on_ms'] == 1800000000000
    assert body['public_fields'] == ['name', 'status', 'assignees']
    assert body['token'] == 'abc-secret-token'
    assert body['seo_optimized'] is False


def test_apply_task_no_sharing_skips_write():
    """Task sem sharing field: NÃO escreve (preserva estado anterior)."""
    supa = MockSupa()
    t = _sample_task()
    t['sharing'] = None  # already None in _sample_task, mas explicit
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['sharing_synced'] == 0
    assert len(supa.writes_to('god_clickup_task_sharing')) == 0


def test_apply_task_sharing_partial_object_works():
    """Sharing pode vir com só alguns campos (ClickUp manda só o que mudou)."""
    supa = MockSupa()
    t = _sample_task()
    t['sharing'] = {'public': False}  # only one field
    res = apply_task_snapshot(t, source='bootstrap', _supa_fn=supa)
    assert res['counters']['sharing_synced'] == 1
    body = supa.writes_to('god_clickup_task_sharing')[0]['body']
    assert body['public'] is False
    assert body['public_share_expires_on_ms'] is None
    assert body['token'] is None
