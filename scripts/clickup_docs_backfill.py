"""Backfill dos Docs do ClickUp (API v3) -> god_clickup_docs + god_clickup_doc_pages.

Pagina /workspaces/{ws}/docs por next_cursor ate vazio. Pra cada doc faz upsert
em god_clickup_docs, busca as paginas (content markdown) e faz upsert em
god_clickup_doc_pages, setando page_count no doc. Idempotente (on_conflict).

Uso:
  CLICKUP_API_TOKEN=... CLICKUP_TEAM_ID=... SUPABASE_URL=... \\
  SUPABASE_SERVICE_ROLE_KEY=... python3 scripts/clickup_docs_backfill.py [--dry-run] [--limit N]

  # via Railway (injeta as env do projeto):
  railway run python3 scripts/clickup_docs_backfill.py

Env obrigatorias: CLICKUP_API_TOKEN, CLICKUP_TEAM_ID, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY.
"""

import os
import sys
import json
import urllib.request
import urllib.error
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'app', 'backend'))


def _make_supa_fn():
    base = os.environ.get('SUPABASE_URL', '').rstrip('/')
    # backend Spalla usa SUPABASE_SERVICE_KEY; aceita SERVICE_ROLE_KEY como fallback
    key = (os.environ.get('SUPABASE_SERVICE_KEY')
           or os.environ.get('SUPABASE_SERVICE_ROLE_KEY', ''))
    if not base or not key:
        raise RuntimeError('SUPABASE_URL e SUPABASE_SERVICE_KEY obrigatorias')

    def _supa_fn(method, path, body=None, extra_prefer=None):
        url = f"{base}/rest/v1/{path}"
        headers = {
            'apikey': key,
            'Authorization': f'Bearer {key}',
            'Content-Type': 'application/json',
            'Prefer': extra_prefer or 'return=representation',
        }
        data = json.dumps(body).encode('utf-8') if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                txt = r.read().decode('utf-8')
                return json.loads(txt) if txt else None
        except urllib.error.HTTPError as e:
            sys.stderr.write(f"[supa] {method} {path} -> {e.code}: {e.read()[:300]}\n")
            raise

    return _supa_fn


def _to_iso(ms):
    """Epoch ms (int/str) -> ISO 8601 UTC. None/'' -> None."""
    if ms in (None, '', 0, '0'):
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def _upsert(supa_fn, table, conflict_col, row):
    path = f"{table}?on_conflict={conflict_col}"
    supa_fn('POST', path, row,
            extra_prefer='resolution=merge-duplicates,return=minimal')


def _doc_row(d):
    parent = d.get('parent') or {}
    if not isinstance(parent, dict):
        parent = {}
    return {
        'clickup_doc_id': str(d.get('id')),
        'workspace_id': d.get('workspace_id'),
        'name': d.get('name'),
        'parent_id': str(parent.get('id')) if parent.get('id') is not None else None,
        'parent_type': parent.get('type'),
        'creator_user_id': d.get('creator'),
        'public': bool(d.get('public', False)),
        'doc_type': d.get('type'),
        'deleted': bool(d.get('deleted', False)),
        'date_created': _to_iso(d.get('date_created')),
        'date_updated': _to_iso(d.get('date_updated')),
        'raw': d,
    }


def _to_num(v):
    """order_index -> numero (int/float) ou None. Aceita string numerica."""
    if v in (None, ''):
        return None
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return None


def _page_row(p, doc_id):
    oi = _to_num(p.get('order_index', p.get('orderindex')))  # v3 usa order_index (underscore)
    return {
        'clickup_page_id': str(p.get('id')),
        'clickup_doc_id': str(doc_id),
        'parent_page_id': str(p.get('parent_page_id')) if p.get('parent_page_id') else None,
        'workspace_id': p.get('workspace_id'),
        'name': p.get('name'),
        'content': p.get('content'),
        'creator_user_id': p.get('creator_id'),
        'edited_by': p.get('edited_by'),
        'deleted': bool(p.get('deleted', False)),
        'archived': bool(p.get('archived', False)),
        'protected': bool(p.get('protected', False)),
        'orderindex': oi,
        'date_created': _to_iso(p.get('date_created')),
        'date_updated': _to_iso(p.get('date_updated')),
        'date_edited': _to_iso(p.get('date_edited')),
        'raw': p,
    }


def main():
    argv = sys.argv[1:]
    dry_run = '--dry-run' in argv
    limit = 100
    if '--limit' in argv:
        try:
            limit = int(argv[argv.index('--limit') + 1])
        except (IndexError, ValueError):
            pass

    from clickup_client import get_client  # type: ignore
    client = get_client()
    supa_fn = _make_supa_fn() if not dry_run else None
    ws = client.team_id

    n_docs = n_pages = n_doc_err = n_page_err = 0
    cursor = None
    print(f"== backfill docs workspace {ws} (dry_run={dry_run}, limit={limit}) ==")

    while True:
        resp = client.list_docs(workspace_id=ws, cursor=cursor, limit=limit)
        docs = resp.get('docs', []) if isinstance(resp, dict) else (resp or [])
        for d in docs:
            doc_id = str(d.get('id'))
            try:
                pages = client.get_doc_pages(doc_id, workspace_id=ws)
            except Exception as e:  # noqa: BLE001
                sys.stderr.write(f"[pages] doc {doc_id} falhou: {e}\n")
                pages = []
                n_page_err += 1
            row = _doc_row(d)
            row['page_count'] = len(pages)
            if dry_run:
                print(f"  DRY doc {doc_id} '{row['name']}' pages={len(pages)}")
            else:
                try:
                    _upsert(supa_fn, 'god_clickup_docs', 'clickup_doc_id', row)
                    n_docs += 1
                except Exception as e:  # noqa: BLE001
                    sys.stderr.write(f"[doc] {doc_id} upsert falhou: {e}\n")
                    n_doc_err += 1
                    continue
                for p in pages:
                    try:
                        _upsert(supa_fn, 'god_clickup_doc_pages', 'clickup_page_id',
                                _page_row(p, doc_id))
                        n_pages += 1
                    except Exception as e:  # noqa: BLE001
                        sys.stderr.write(f"[page] doc {doc_id} page {p.get('id')} falhou: {e}\n")
                        n_page_err += 1
        cursor = resp.get('next_cursor') if isinstance(resp, dict) else None
        if not cursor:
            break

    print(f"\n== FIM == docs={n_docs} pages={n_pages} doc_err={n_doc_err} page_err={n_page_err}")


if __name__ == '__main__':
    main()
