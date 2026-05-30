"""Read layer for the ClickUp mirror frontend explorer.

Serves the god_clickup_* mirror to the Spalla UI. The frontend uses the PUBLIC
anon key, and the mirror has no anon RLS read policy (intentional — it holds all
internal task data), so these functions run server-side via the injected service-
role `supa_fn` and are exposed through JWT-gated endpoints in 14-APP-server.

All functions are pure (supa_fn injectable) for tests. PostgREST has no declared
FKs between mirror tables, so we stitch related rows in Python. Assignees/comment
authors store only clickup_user_id → resolved via god_clickup_members.

Column names verified against the live schema (2026-05-29).
Feature: ClickUp Mirror Frontend Explorer.
"""

from __future__ import annotations

from typing import Callable, Optional
from urllib.parse import quote


def _rows(supa_fn: Callable, path: str) -> list:
    r = supa_fn('GET', path)
    return r if isinstance(r, list) else []


def _in_list(values) -> str:
    safe = [str(v).replace('"', '') for v in values if v is not None]
    return '(' + ','.join(f'"{v}"' for v in safe) + ')'


def _members_map(supa_fn: Callable) -> dict:
    """clickup_user_id -> {username, profile_picture, email, initials, color}."""
    members = _rows(supa_fn,
        "god_clickup_members?select=clickup_user_id,username,profile_picture,email,initials,color")
    return {str(m.get('clickup_user_id')): {
        'user_id': m.get('clickup_user_id'),
        'username': m.get('username'),
        'profile_picture': m.get('profile_picture'),
        'email': m.get('email'),
        'initials': m.get('initials'),
        'color': m.get('color'),
    } for m in members}


# ---------------------------------------------------------------------------
# Tree: spaces -> folders -> lists (+ folderless lists)
# ---------------------------------------------------------------------------

def get_tree(*, supa_fn: Callable, include_archived: bool = False) -> dict:
    arch = '' if include_archived else '&archived=eq.false'
    spaces = _rows(supa_fn,
        f"god_clickup_spaces?select=clickup_space_id,name,archived{arch}&order=name.asc")
    folders = _rows(supa_fn,
        f"god_clickup_folders?select=clickup_folder_id,clickup_space_id,name,task_count,archived{arch}"
        "&order=name.asc")
    lists = _rows(supa_fn,
        f"god_clickup_lists?select=clickup_list_id,clickup_folder_id,clickup_space_id,name,task_count,archived{arch}"
        "&order=name.asc")

    folders_by_space: dict = {}
    for f in folders:
        folders_by_space.setdefault(f.get('clickup_space_id'), []).append({
            'id': f.get('clickup_folder_id'), 'name': f.get('name'),
            'task_count': f.get('task_count'), 'lists': [],
        })
    folder_index = {fo['id']: fo for fos in folders_by_space.values() for fo in fos}

    folderless_by_space: dict = {}
    for l in lists:
        node = {'id': l.get('clickup_list_id'), 'name': l.get('name'),
                'task_count': l.get('task_count')}
        fid = l.get('clickup_folder_id')
        if fid and fid in folder_index:
            folder_index[fid]['lists'].append(node)
        else:
            folderless_by_space.setdefault(l.get('clickup_space_id'), []).append(node)

    tree = []
    for s in spaces:
        sid = s.get('clickup_space_id')
        tree.append({'id': sid, 'name': s.get('name'),
                     'folders': folders_by_space.get(sid, []),
                     'folderless_lists': folderless_by_space.get(sid, [])})
    return {'spaces': tree,
            'counts': {'spaces': len(spaces), 'folders': len(folders), 'lists': len(lists)}}


# ---------------------------------------------------------------------------
# Tasks for a list
# ---------------------------------------------------------------------------

def _attach_assignees_tags(supa_fn: Callable, tasks: list, members: dict) -> list:
    ids = [t['clickup_task_id'] for t in tasks if t.get('clickup_task_id')]
    if not ids:
        return tasks
    clause = _in_list(ids)
    assignees = _rows(supa_fn,
        f"god_clickup_task_assignees?select=clickup_task_id,clickup_user_id,role"
        f"&clickup_task_id=in.{clause}")
    tags = _rows(supa_fn,
        f"god_clickup_task_tags?select=clickup_task_id,tag_name&clickup_task_id=in.{clause}")
    a_by: dict = {}
    for a in assignees:
        if a.get('role') and str(a.get('role')) not in ('assignee', '1', 'None', ''):
            continue  # only direct assignees in the summary; watchers/groups omitted
        m = members.get(str(a.get('clickup_user_id'))) or {'user_id': a.get('clickup_user_id')}
        a_by.setdefault(a['clickup_task_id'], []).append(m)
    t_by: dict = {}
    for tg in tags:
        t_by.setdefault(tg['clickup_task_id'], []).append(tg.get('tag_name'))
    for t in tasks:
        tid = t.get('clickup_task_id')
        t['assignees'] = a_by.get(tid, [])
        t['tags'] = t_by.get(tid, [])
    return tasks


_TASK_SUMMARY_COLS = (
    'clickup_task_id,clickup_list_id,clickup_parent_id,name,status,priority,'
    'due_date_ms,start_date_ms,date_updated_ms,archived'
)


def get_tasks_for_list(list_id: str, *, supa_fn: Callable, page: int = 0,
                       page_size: int = 100, include_archived: bool = False,
                       top_level_only: bool = True) -> dict:
    offset = max(0, page) * page_size
    arch = '' if include_archived else '&archived=eq.false'
    parent = '&clickup_parent_id=is.null' if top_level_only else ''
    path = (f"god_clickup_tasks?select={_TASK_SUMMARY_COLS}"
            f"&clickup_list_id=eq.{quote(str(list_id))}{arch}{parent}"
            f"&order=date_updated_ms.desc.nullslast&offset={offset}&limit={page_size}")
    tasks = _rows(supa_fn, path)
    tasks = _attach_assignees_tags(supa_fn, tasks, _members_map(supa_fn))
    return {'list_id': list_id, 'page': page, 'page_size': page_size,
            'count': len(tasks), 'tasks': tasks}


# ---------------------------------------------------------------------------
# Full task detail
# ---------------------------------------------------------------------------

def get_task_detail(task_id: str, *, supa_fn: Callable) -> Optional[dict]:
    q = quote(str(task_id))
    rows = _rows(supa_fn, f"god_clickup_tasks?select=*&clickup_task_id=eq.{q}&limit=1")
    if not rows:
        return None
    members = _members_map(supa_fn)
    task = _attach_assignees_tags(supa_fn, [rows[0]], members)[0]

    checklists = _rows(supa_fn,
        f"god_clickup_task_checklists?select=clickup_checklist_id,name,resolved_count,unresolved_count,orderindex"
        f"&clickup_task_id=eq.{q}&order=orderindex.asc")
    if checklists:
        cl_ids = _in_list([c['clickup_checklist_id'] for c in checklists])
        items = _rows(supa_fn,
            f"god_clickup_task_checklist_items?select=clickup_checklist_id,clickup_checklist_item_id,name,resolved,orderindex"
            f"&clickup_checklist_id=in.{cl_ids}&order=orderindex.asc")
        items_by: dict = {}
        for it in items:
            items_by.setdefault(it['clickup_checklist_id'], []).append(it)
        for c in checklists:
            c['items'] = items_by.get(c['clickup_checklist_id'], [])

    comments = _rows(supa_fn,
        f"god_clickup_task_comments?select=clickup_comment_id,comment_text,user_id,resolved,date_ms"
        f"&clickup_task_id=eq.{q}&order=date_ms.asc")
    for c in comments:
        c['author'] = members.get(str(c.get('user_id'))) or {'user_id': c.get('user_id')}

    deps = _rows(supa_fn,
        f"god_clickup_task_dependencies?select=depends_on_task_id,dependency_type&clickup_task_id=eq.{q}")
    linked = _rows(supa_fn,
        f"god_clickup_task_linked_tasks?select=linked_to_task_id&clickup_task_id=eq.{q}")
    attachments = _rows(supa_fn,
        f"god_clickup_task_attachments?select=clickup_attachment_id,title,extension,url,thumbnail_small,size,mimetype,date_ms"
        f"&clickup_task_id=eq.{q}")
    subtasks = _attach_assignees_tags(supa_fn, _rows(supa_fn,
        f"god_clickup_tasks?select={_TASK_SUMMARY_COLS}&clickup_parent_id=eq.{q}&order=name.asc"),
        members)

    task['checklists'] = checklists
    task['comments'] = comments
    task['dependencies'] = deps
    task['linked_tasks'] = linked
    task['attachments'] = attachments
    task['subtasks'] = subtasks
    return task


# ---------------------------------------------------------------------------
# Views for a node
# ---------------------------------------------------------------------------

def get_views(parent_type: str, parent_id: str, *, supa_fn: Callable) -> dict:
    col = {'space': 'clickup_space_id', 'folder': 'clickup_folder_id',
           'list': 'clickup_list_id'}.get(parent_type)
    if not col:
        return {'parent_type': parent_type, 'parent_id': parent_id, 'count': 0,
                'views': [], 'error': 'invalid parent_type'}
    views = _rows(supa_fn,
        f"god_clickup_views?select=clickup_view_id,name,type,parent_type,visibility,protected,raw"
        f"&{col}=eq.{quote(str(parent_id))}&order=orderindex.asc")
    return {'parent_type': parent_type, 'parent_id': parent_id,
            'count': len(views), 'views': views}
