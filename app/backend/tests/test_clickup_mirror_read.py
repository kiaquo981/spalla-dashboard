"""Tests for clickup_mirror_read — the frontend explorer read layer.

Covers tree assembly (folder nesting + folderless), task summary with assignees
resolved via members + tags, full task detail stitching, and views parent-column
mapping. MockSupa routes GETs by table prefix.
"""

from __future__ import annotations

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import clickup_mirror_read as m  # noqa: E402


class MockSupa:
    def __init__(self, tables):
        self.tables = tables  # {table_name: [rows]}
        self.queries = []

    def __call__(self, method, path, body=None, **kw):
        self.queries.append(path)
        table = path.split('?')[0]
        rows = self.tables.get(table, [])
        # crude filters used by the read layer
        if 'clickup_list_id=eq.' in path:
            v = path.split('clickup_list_id=eq.')[1].split('&')[0]
            rows = [r for r in rows if str(r.get('clickup_list_id')) == v]
        if 'clickup_parent_id=is.null' in path:
            rows = [r for r in rows if not r.get('clickup_parent_id')]
        elif 'clickup_parent_id=eq.' in path:
            v = path.split('clickup_parent_id=eq.')[1].split('&')[0]
            rows = [r for r in rows if str(r.get('clickup_parent_id')) == v]
        if 'clickup_task_id=eq.' in path:
            v = path.split('clickup_task_id=eq.')[1].split('&')[0]
            rows = [r for r in rows if str(r.get('clickup_task_id')) == v]
        if 'archived=eq.false' in path:
            rows = [r for r in rows if not r.get('archived')]
        return list(rows)


def _base_tables():
    return {
        'god_clickup_spaces': [{'clickup_space_id': 'S1', 'name': 'Space One', 'archived': False}],
        'god_clickup_folders': [{'clickup_folder_id': 'F1', 'clickup_space_id': 'S1', 'name': 'Folder', 'task_count': 5, 'archived': False}],
        'god_clickup_lists': [
            {'clickup_list_id': 'L1', 'clickup_folder_id': 'F1', 'clickup_space_id': 'S1', 'name': 'In Folder', 'task_count': 3, 'archived': False},
            {'clickup_list_id': 'L2', 'clickup_folder_id': None, 'clickup_space_id': 'S1', 'name': 'Folderless', 'task_count': 2, 'archived': False},
        ],
        'god_clickup_members': [{'clickup_user_id': 'u9', 'username': 'kaique', 'profile_picture': 'http://x/p.jpg', 'email': 'k@x.com', 'initials': 'KA', 'color': '#fff'}],
        'god_clickup_task_assignees': [{'clickup_task_id': 'T1', 'clickup_user_id': 'u9', 'role': 'assignee'}],
        'god_clickup_task_tags': [{'clickup_task_id': 'T1', 'tag_name': 'urgente'}],
        'god_clickup_tasks': [
            {'clickup_task_id': 'T1', 'clickup_list_id': 'L1', 'clickup_parent_id': None, 'name': 'Task One', 'status': {'status': 'open'}, 'priority': None, 'archived': False, 'date_updated_ms': 100},
            {'clickup_task_id': 'T1s', 'clickup_list_id': 'L1', 'clickup_parent_id': 'T1', 'name': 'Sub', 'status': {'status': 'open'}, 'archived': False},
        ],
        'god_clickup_task_checklists': [{'clickup_checklist_id': 'C1', 'clickup_task_id': 'T1', 'name': 'CL', 'resolved_count': 1, 'unresolved_count': 1, 'orderindex': 0}],
        'god_clickup_task_checklist_items': [{'clickup_checklist_id': 'C1', 'clickup_checklist_item_id': 'CI1', 'name': 'item', 'resolved': False, 'orderindex': 0}],
        'god_clickup_task_comments': [{'clickup_comment_id': 'cm1', 'clickup_task_id': 'T1', 'comment_text': 'hi', 'user_id': 'u9', 'resolved': False, 'date_ms': 50}],
        'god_clickup_task_dependencies': [{'clickup_task_id': 'T1', 'depends_on_task_id': 'T0', 'dependency_type': 0}],
        'god_clickup_task_linked_tasks': [{'clickup_task_id': 'T1', 'linked_to_task_id': 'T2'}],
        'god_clickup_task_attachments': [],
        'god_clickup_views': [{'clickup_view_id': 'V1', 'name': 'Board', 'type': 'board', 'parent_type': 'space', 'clickup_space_id': 'S1'}],
    }


def test_tree_nests_folder_lists_and_separates_folderless():
    supa = MockSupa(_base_tables())
    tree = m.get_tree(supa_fn=supa)
    assert tree['counts'] == {'spaces': 1, 'folders': 1, 'lists': 2}
    space = tree['spaces'][0]
    assert space['name'] == 'Space One'
    assert space['folders'][0]['lists'][0]['id'] == 'L1'   # nested under folder
    assert space['folderless_lists'][0]['id'] == 'L2'       # folderless separated


def test_tasks_resolve_assignees_via_members_and_tags():
    supa = MockSupa(_base_tables())
    r = m.get_tasks_for_list('L1', supa_fn=supa)
    assert r['count'] == 1                       # only top-level (sub excluded)
    t = r['tasks'][0]
    assert t['assignees'][0]['username'] == 'kaique'
    assert t['assignees'][0]['profile_picture'] == 'http://x/p.jpg'
    assert t['tags'] == ['urgente']


def test_task_detail_stitches_all_relations():
    supa = MockSupa(_base_tables())
    det = m.get_task_detail('T1', supa_fn=supa)
    assert det['name'] == 'Task One'
    assert det['checklists'][0]['items'][0]['clickup_checklist_item_id'] == 'CI1'
    assert det['comments'][0]['author']['username'] == 'kaique'
    assert det['dependencies'][0]['depends_on_task_id'] == 'T0'
    assert det['linked_tasks'][0]['linked_to_task_id'] == 'T2'
    assert det['subtasks'][0]['clickup_task_id'] == 'T1s'


def test_task_detail_missing_returns_none():
    supa = MockSupa(_base_tables())
    assert m.get_task_detail('NOPE', supa_fn=supa) is None


def test_views_maps_parent_type_to_column():
    supa = MockSupa(_base_tables())
    v = m.get_views('space', 'S1', supa_fn=supa)
    assert v['count'] == 1 and v['views'][0]['type'] == 'board'
    assert any('clickup_space_id=eq.S1' in q for q in supa.queries)
    bad = m.get_views('bogus', 'X', supa_fn=supa)
    assert bad['count'] == 0 and 'error' in bad