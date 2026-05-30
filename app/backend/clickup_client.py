"""ClickUp API v2 client — READ-ONLY wrapper with token bucket + exponential backoff.

This module is stdlib-only (urllib + json + threading + collections). It exposes
GET endpoints to ClickUp API v2 with a 90 req/min token bucket and exponential
backoff on 5xx / 429. POST/PUT/DELETE operations live in `clickup_admin.py` (E1).

Singleton access via `get_client()` — lazy-init thread-safe (double-checked locking).
The module does NOT instantiate on import; `CLICKUP_API_TOKEN` may be absent at
import time and only `get_client()` will raise.

Story: E0.S5 (EPIC-CLICKUP-MIRROR-E0).
"""

import os
import json
import time
import threading
import urllib.request
import urllib.error
from urllib.parse import quote
from collections import deque


class TokenBucket:
    """Sliding-window token bucket: at most `rate` tokens per `per` seconds.

    Thread-safe via `threading.Lock`. Sleeps inside the lock when blocked — this
    is an accepted trade-off for simplicity (head-of-line blocking under very
    high concurrency, see Story E0.S5 risk table).
    """

    def __init__(self, rate=90, per=60):
        self.rate = rate  # tokens allowed per window
        self.per = per    # window length in seconds
        self.timestamps = deque()
        self.lock = threading.Lock()

    def consume(self, n=1):
        """Block until `n` tokens become available, then consume them."""
        with self.lock:
            now = time.time()
            # Drop timestamps older than the window
            while self.timestamps and now - self.timestamps[0] > self.per:
                self.timestamps.popleft()
            # If no room for n tokens, sleep until the oldest timestamp expires
            if len(self.timestamps) + n > self.rate:
                sleep_for = self.per - (now - self.timestamps[0]) + 0.01
                if sleep_for > 0:
                    time.sleep(sleep_for)
                # Re-drop expired timestamps after sleep
                now = time.time()
                while self.timestamps and now - self.timestamps[0] > self.per:
                    self.timestamps.popleft()
            for _ in range(n):
                self.timestamps.append(time.time())


class ClickUpClient:
    """READ-ONLY wrapper for ClickUp API v2.

    - Singleton via `get_client()`.
    - Token bucket 90 req/min by default (matches ClickUp limit).
    - Exponential backoff on 5xx; respects `X-RateLimit-Reset` on 429.
    - DOES NOT expose POST/PUT/DELETE — write operations live in
      `clickup_admin.py` (Story E1).
    """

    BASE = 'https://api.clickup.com/api/v2'
    BASE_V3 = 'https://api.clickup.com/api/v3'  # Docs vivem na v3 (base diferente)

    def __init__(self, token=None, team_id=None, bucket_rate=90, bucket_per=60):
        self.token = token or os.environ.get('CLICKUP_API_TOKEN', '')
        self.team_id = team_id or os.environ.get('CLICKUP_TEAM_ID', '')
        if not self.token:
            raise RuntimeError('CLICKUP_API_TOKEN not configured')
        self.bucket = TokenBucket(rate=bucket_rate, per=bucket_per)

    def _get(self, path, params=None, retries=3):
        """GET with rate limit + exponential backoff. READ-ONLY (no POST/PUT/DELETE)."""
        # Guard: callers passing retries<1 would silently return None below.
        if retries < 1:
            retries = 1
        self.bucket.consume(1)
        if params:
            qs = '&'.join(
                f"{k}={quote(str(v))}"
                for k, v in params.items() if v is not None
            )
            url = f"{self.BASE}{path}?{qs}" if qs else f"{self.BASE}{path}"
        else:
            url = f"{self.BASE}{path}"
        for attempt in range(retries):
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        'Authorization': self.token,
                        'Content-Type': 'application/json',
                    },
                )
                with urllib.request.urlopen(req, timeout=20) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    # Use X-RateLimit-Reset if available; fallback 60s; cap 120s
                    try:
                        wait = int(e.headers.get('X-RateLimit-Reset', 60))
                    except (TypeError, ValueError):
                        wait = 60
                    time.sleep(min(wait, 120))
                    continue
                if e.code >= 500 and attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise

    # ===== Domain methods (READ-ONLY) =====

    def get_team(self, team_id=None):
        return self._get(f"/team/{team_id or self.team_id}").get('team', {})

    def list_spaces(self, team_id=None, archived=False):
        return self._get(
            f"/team/{team_id or self.team_id}/space",
            {'archived': str(archived).lower()},
        ).get('spaces', [])

    def list_folders(self, space_id, archived=False):
        return self._get(
            f"/space/{space_id}/folder",
            {'archived': str(archived).lower()},
        ).get('folders', [])

    def list_folderless_lists(self, space_id, archived=False):
        return self._get(
            f"/space/{space_id}/list",
            {'archived': str(archived).lower()},
        ).get('lists', [])

    def list_lists(self, folder_id, archived=False):
        return self._get(
            f"/folder/{folder_id}/list",
            {'archived': str(archived).lower()},
        ).get('lists', [])

    def list_tasks(self, list_id, page=0, include_closed=True,
                   subtasks=True, date_updated_gt=None):
        params = {
            'page': page,
            'include_closed': str(include_closed).lower(),
            'subtasks': str(subtasks).lower(),
        }
        if date_updated_gt:
            params['date_updated_gt'] = date_updated_gt
        return self._get(f"/list/{list_id}/task", params).get('tasks', [])

    def get_task(self, task_id, include_subtasks=True, include_attachments=False):
        """GET a single task.

        `include_attachments=True` makes ClickUp return the `attachments[]` array
        — the BULK list endpoint (`/list/{id}/task`) does NOT include attachments,
        so the webhook path (E1) MUST use this to mirror anexos. Reconcile/bootstrap
        use the bulk endpoint and therefore never populate attachments.
        """
        return self._get(
            f"/task/{task_id}",
            {
                'include_subtasks': str(include_subtasks).lower(),
                'include_attachments': str(include_attachments).lower(),
            },
        )

    def get_list(self, list_id):
        """GET a single list (returns space + folder context). Used by E1 webhook
        list* events to resolve space_id/folder_id before upsert."""
        return self._get(f"/list/{list_id}")

    def get_folder(self, folder_id):
        """GET a single folder (returns space context). Used by E1 webhook folder* events."""
        return self._get(f"/folder/{folder_id}")

    def get_space(self, space_id):
        """GET a single space. Used by E1 webhook space* events."""
        return self._get(f"/space/{space_id}")

    def list_comments(self, task_id):
        return self._get(f"/task/{task_id}/comment").get('comments', [])

    def list_time_entries(self, team_id=None, task_id=None,
                          start_date=None, end_date=None):
        """List time entries.

        IMPORTANT: ClickUp API limits results to the last ~30 days when
        `start_date` is not provided. Callers needing older entries MUST pass
        `start_date` as an epoch-ms integer. Same goes for paginating large
        ranges via successive `start_date`/`end_date` windows.
        """
        params = {}
        if task_id:
            params['task_id'] = task_id
        if start_date:
            params['start_date'] = start_date
        if end_date:
            params['end_date'] = end_date
        return self._get(
            f"/team/{team_id or self.team_id}/time_entries",
            params,
        ).get('data', [])

    def list_custom_fields(self, list_id):
        return self._get(f"/list/{list_id}/field").get('fields', [])

    def list_custom_items(self, team_id=None):
        """List custom task types do workspace (/team/{id}/custom_item).

        ClickUp retorna {'custom_items': [{id, name, description, avatar, ...}]}
        Tier 1 mirror — usado por _phase_custom_items pra popular catálogo.
        """
        return self._get(
            f"/team/{team_id or self.team_id}/custom_item"
        ).get('custom_items', [])

    def list_views(self, parent_type, parent_id):
        """List views attached to a space / folder / list.

        `parent_type` MUST be one of {'space', 'folder', 'list'}. Any other
        value raises ValueError before any HTTP call.
        """
        if parent_type not in ('space', 'folder', 'list'):
            raise ValueError(
                f"parent_type must be 'space'|'folder'|'list', got {parent_type!r}"
            )
        return self._get(f"/{parent_type}/{parent_id}/view").get('views', [])

    def list_webhooks(self, team_id=None):
        """GET only — register/delete webhooks lives in clickup_admin.py (E1)."""
        return self._get(
            f"/team/{team_id or self.team_id}/webhook"
        ).get('webhooks', [])

    # ===== API v3 (Docs) =====
    # Docs do ClickUp vivem na API v3, base diferente da v2. Mesmo token +
    # mesmo token bucket + mesmo backoff; só muda a base URL. READ-ONLY.

    def _get_v3(self, path, params=None, retries=3):
        """GET na API v3 (READ-ONLY). Espelha _get mas com BASE_V3.

        `workspace_id` na v3 == `team_id` na v2.
        """
        if retries < 1:
            retries = 1
        self.bucket.consume(1)
        if params:
            qs = '&'.join(
                f"{k}={quote(str(v))}"
                for k, v in params.items() if v is not None
            )
            url = f"{self.BASE_V3}{path}?{qs}" if qs else f"{self.BASE_V3}{path}"
        else:
            url = f"{self.BASE_V3}{path}"
        for attempt in range(retries):
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        'Authorization': self.token,
                        'Content-Type': 'application/json',
                    },
                )
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    try:
                        wait = int(e.headers.get('X-RateLimit-Reset', 60))
                    except (TypeError, ValueError):
                        wait = 60
                    time.sleep(min(wait, 120))
                    continue
                if e.code >= 500 and attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise

    def list_docs(self, workspace_id=None, cursor=None, limit=100):
        """List docs do workspace (GET /workspaces/{ws}/docs).

        Retorna o dict cru {'docs': [...], 'next_cursor': '...'}. Pagina via
        `cursor` (next_cursor da resposta anterior) — caller faz o loop até
        next_cursor vazio. Filtra deleted/archived por padrão.
        """
        ws = workspace_id or self.team_id
        params = {
            'deleted': 'false',
            'archived': 'false',
            'limit': limit,
        }
        if cursor:
            params['next_cursor'] = cursor
        return self._get_v3(f"/workspaces/{ws}/docs", params)

    def get_doc_pages(self, doc_id, workspace_id=None, content_format='text/md'):
        """Páginas de um doc (GET /workspaces/{ws}/docs/{doc}/pages).

        `max_page_depth=-1` traz a árvore inteira achatada. `content_format`
        'text/md' devolve o conteúdo já em markdown. Retorna lista de páginas.
        """
        ws = workspace_id or self.team_id
        res = self._get_v3(
            f"/workspaces/{ws}/docs/{doc_id}/pages",
            {'content_format': content_format, 'max_page_depth': -1},
        )
        return res if isinstance(res, list) else res.get('pages', [])


# Singleton accessible via get_client()
_client_instance = None
_client_lock = threading.Lock()


def get_client():
    """Return ClickUpClient singleton (lazy-init, thread-safe double-check locking)."""
    global _client_instance
    if _client_instance is None:
        with _client_lock:
            if _client_instance is None:
                _client_instance = ClickUpClient()
    return _client_instance
