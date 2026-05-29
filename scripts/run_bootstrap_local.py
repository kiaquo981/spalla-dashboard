#!/usr/bin/env python3
"""
run_bootstrap_local.py — Roda o bootstrap ClickUp Mirror direto no teu Mac.

Por que existe: Railway está reciclando o container a cada ~15-20min,
matando o bootstrap em curso (orphan zombie pattern documentado). Esse
script importa run_bootstrap direto do clickup_bootstrap.py e injeta um
supa_fn que bate no Supabase REST API com SERVICE_KEY do env.

Uso:
    export SUPABASE_URL=https://<projeto>.supabase.co
    export SUPABASE_SERVICE_KEY=<service_role_key>
    export CLICKUP_API_TOKEN=pk_152571479_...
    export CLICKUP_TEAM_ID=9011530618
    python3 scripts/run_bootstrap_local.py

Stdlib only. Sem requests/httpx.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import sys
import time
import urllib.parse
import uuid
from datetime import datetime, timezone

# Adiciona app/backend ao path pra importar clickup_bootstrap
HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(os.path.dirname(HERE), 'app', 'backend')
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from clickup_bootstrap import run_bootstrap  # noqa: E402
from clickup_client import ClickUpClient  # noqa: E402


# ---------------------------------------------------------------------------
# Supabase REST client minimal
# ---------------------------------------------------------------------------

SUPABASE_URL = os.environ.get('SUPABASE_URL', '').rstrip('/')
SUPABASE_SERVICE_KEY = os.environ.get('SUPABASE_SERVICE_KEY', '')

if not SUPABASE_URL or not SUPABASE_SERVICE_KEY:
    print('ERRO: exporte SUPABASE_URL e SUPABASE_SERVICE_KEY antes de rodar', file=sys.stderr)
    sys.exit(2)


class SupabaseResponse:
    """Mimic da SupabaseResponse de 14-APP-server.py (dict/list-like + .status_code)."""
    def __init__(self, body, status_code):
        self._body = body
        self.status_code = status_code
        self.text = json.dumps(body) if not isinstance(body, str) else body

    def json(self):
        return self._body

    def __iter__(self):
        if isinstance(self._body, list):
            return iter(self._body)
        return iter([])

    def __len__(self):
        if isinstance(self._body, list):
            return len(self._body)
        return 0

    def __bool__(self):
        if isinstance(self._body, list):
            return bool(self._body)
        return bool(self._body)

    def __repr__(self):
        return f"<SupabaseResponse status={self.status_code}>"


def supabase_request(method, path, body=None, extra_prefer=None, timeout=None):
    """Bate no /rest/v1/{path} do Supabase com SERVICE_KEY."""
    parsed = urllib.parse.urlparse(SUPABASE_URL)
    host = parsed.netloc
    conn = http.client.HTTPSConnection(host, timeout=timeout or 30)

    headers = {
        'apikey': SUPABASE_SERVICE_KEY,
        'Authorization': f'Bearer {SUPABASE_SERVICE_KEY}',
        'Content-Type': 'application/json',
    }
    prefer = 'return=representation'
    if extra_prefer:
        prefer = f'{prefer}, {extra_prefer}'
    headers['Prefer'] = prefer

    url = f'/rest/v1/{path}'
    data = json.dumps(body).encode() if body else None

    try:
        conn.request(method, url, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        status = resp.status

        if status in (200, 201):
            parsed_body = json.loads(raw) if raw else {}
            if isinstance(parsed_body, list):
                # Anexa .status_code mantendo comportamento list
                class SList(list):
                    pass
                sl = SList(parsed_body)
                sl.status_code = status
                sl.text = raw.decode() if raw else ''
                sl.json = lambda: list(sl)
                return sl
            sr = SupabaseResponse(parsed_body, status)
            return sr
        elif status == 204:
            # DELETE returns 204 no content
            return SupabaseResponse({}, status)
        else:
            # 4xx/5xx — não raise, devolve com status_code (smoke probe testa)
            try:
                err_body = json.loads(raw) if raw else {}
            except (ValueError, json.JSONDecodeError):
                err_body = {'raw': raw.decode(errors='replace') if raw else ''}
            return SupabaseResponse(err_body, status)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Rodar bootstrap
# ---------------------------------------------------------------------------

def main():
    team_id = os.environ.get('CLICKUP_TEAM_ID', '9011530618')
    token = os.environ.get('CLICKUP_API_TOKEN')
    if not token:
        print('ERRO: exporte CLICKUP_API_TOKEN antes de rodar', file=sys.stderr)
        sys.exit(2)

    job_id = str(uuid.uuid4())
    print(f'[bootstrap] job_id={job_id}')
    print(f'[bootstrap] team_id={team_id}')
    print(f'[bootstrap] supabase={SUPABASE_URL}')
    print(f'[bootstrap] started_at={datetime.now(timezone.utc).isoformat()}')
    print(f'[bootstrap] -------------------------------------------')

    # ClickUp client com token injetado via env
    os.environ['CLICKUP_API_TOKEN'] = token
    os.environ['CLICKUP_TEAM_ID'] = team_id
    clickup = ClickUpClient()

    started = time.time()
    try:
        result = run_bootstrap(
            team_id=team_id,
            dry_run=False,
            scope='full',
            job_id=job_id,
            _supa_fn=supabase_request,
            _clickup=clickup,
        )
        elapsed = time.time() - started
        print(f'\n[bootstrap] -------------------------------------------')
        print(f'[bootstrap] outcome={result["outcome"]}')
        print(f'[bootstrap] elapsed={elapsed/60:.1f}min')
        print(f'[bootstrap] counters={json.dumps(result["counters"], indent=2)}')
        if result.get('errors'):
            print(f'[bootstrap] errors={json.dumps(result["errors"], indent=2)}')
        return 0 if result['outcome'] == 'finished' else 1
    except KeyboardInterrupt:
        print('\n[bootstrap] ABORTED via Ctrl-C', file=sys.stderr)
        return 130


if __name__ == '__main__':
    sys.exit(main())
