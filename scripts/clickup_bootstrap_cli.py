#!/usr/bin/env python3
"""
CLI bootstrap do ClickUp Mirror — Story E0.S8.

Dispara o endpoint POST /api/clickup/admin/bootstrap-full do backend Spalla
e monitora progresso via polling do bootstrap-status.

Auth verify (T0 da story): handler em 14-APP-server.py usa check_auth_any()
(linha ~238-251) que aceita 'Authorization: Bearer <token>' como primeiro
mecanismo. Esta CLI envia Bearer.

stdlib-only: argparse + urllib + json + time + sys + os + datetime. Nenhuma
dep externa (requests/httpx) — pra rodar direto no Railway sem pip install.

Uso:
    python scripts/clickup_bootstrap_cli.py --url URL --token TOKEN [opcoes]

Ver docs/RUNBOOK-CLICKUP-MIRROR.md §Bootstrap pra exemplos.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# Default polling — overridável via flags
DEFAULT_INTERVAL = 15
DEFAULT_MAX_WAIT = 7200          # 2h
DEFAULT_HTTP_TIMEOUT = 30
CONSECUTIVE_FAIL_LIMIT = 5       # 5 polls falhos seguidos = backend unreachable

# Exit codes
EXIT_OK = 0
EXIT_PARTIAL_OR_UNREACHABLE = 1
EXIT_ERROR_OR_ABORTED = 2
EXIT_BAD_ARGS = 2
EXIT_TIMEOUT = 124

# Estado global de --json mode (lido pelo helper _color)
_json_mode = False


# ============================================================
# HTTP helper (stdlib urllib)
# ============================================================

def _request(method: str, url: str, headers: dict, body: dict | None = None,
             timeout: int = DEFAULT_HTTP_TIMEOUT) -> tuple[int | None, dict | None, str | None]:
    """
    HTTP request stdlib-only. Retorna (status_code, parsed_json, error_msg).

    Nunca levanta exceção pro caller — captura URLError/HTTPError/JSON-decode.
    Em falha: (None, None, msg). Em sucesso: (status, body_or_None, None).
    """
    data = None
    if body is not None:
        data = json.dumps(body).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status = r.status
            raw = r.read().decode('utf-8') if r.length != 0 else ''
            if not raw:
                return status, None, None
            try:
                return status, json.loads(raw), None
            except json.JSONDecodeError as je:
                return status, None, f'JSON decode error: {je}'
    except urllib.error.HTTPError as he:
        try:
            err_body = he.read().decode('utf-8') if he.fp else ''
        except Exception:
            err_body = ''
        return he.code, None, f'HTTP {he.code}: {err_body[:200]}'
    except urllib.error.URLError as ue:
        return None, None, f'URL error: {ue.reason}'
    except (TimeoutError, ConnectionError) as ce:
        return None, None, f'Connection error: {ce}'
    except Exception as e:
        return None, None, f'Unexpected: {type(e).__name__}: {e}'


# ============================================================
# Color helper — AC12 (TTY guard + suppress in --json)
# ============================================================

def _color(s: str, code: str) -> str:
    """ANSI color only if stdout is TTY and not in --json mode."""
    if _json_mode:
        return s
    if not sys.stdout.isatty():
        return s
    return f'\033[{code}m{s}\033[0m'


GREEN = '32'
YELLOW = '33'
RED = '31'
BOLD = '1'


# ============================================================
# Output helpers
# ============================================================

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _emit_jsonl(current_phase: str | None, counters: dict | None, outcome: str | None,
                extra: dict | None = None) -> None:
    """Emite 1 linha JSONL no stdout (AC9)."""
    line = {
        'ts': _now_iso(),
        'current_phase': current_phase,
        'counters': counters or {},
        'outcome': outcome,
    }
    if extra:
        line.update(extra)
    print(json.dumps(line), flush=True)


def _emit_text(msg: str, color_code: str | None = None) -> None:
    """Emite linha de texto formatada no stdout (não --json)."""
    ts = datetime.now(timezone.utc).strftime('%H:%M:%S')
    line = f'[{ts}] {msg}'
    if color_code:
        line = _color(line, color_code)
    print(line, flush=True)


def _build_auth_headers(token: str) -> dict:
    """Auto-detecta tipo de token pelo prefix e monta o header correto.

    - `sk_spalla_*` → API key de serviço → header `X-API-Key`
    - Qualquer outro → tratado como JWT → header `Authorization: Bearer`

    Backend `check_auth_any` aceita ambos os caminhos. API keys (role=admin
    ou role=integration) NÃO expiram, suportam audit via `last_used_at`, e
    são revogáveis individualmente — preferidas pra automação de longo prazo.
    JWTs duram ~1h e exigem refresh — só usar pra fluxos humanos.
    """
    headers = {'Content-Type': 'application/json'}
    if token.startswith('sk_spalla_'):
        headers['X-API-Key'] = token
    else:
        headers['Authorization'] = f'Bearer {token}'
    return headers


def _emit_err(msg: str) -> None:
    """Sempre stderr."""
    print(f'[ERROR] {msg}', file=sys.stderr, flush=True)


# ============================================================
# Bootstrap operations
# ============================================================

def run_dry_run(base_url: str, token: str, scope: str) -> int:
    """
    Dispara POST com dry_run=true e exibe contagens previstas.

    Returns exit code.
    """
    url = f'{base_url.rstrip("/")}/api/clickup/admin/bootstrap-full?dry_run=true&scope={scope}'
    headers = _build_auth_headers(token)

    if _json_mode:
        _emit_jsonl(current_phase='dry_run_start', counters={}, outcome=None,
                    extra={'scope': scope})
    else:
        _emit_text(f'Disparando dry-run (scope={scope})...', BOLD)

    status, body, err = _request('POST', url, headers)
    if err:
        _emit_err(f'Dry-run falhou: {err}')
        if _json_mode:
            _emit_jsonl(current_phase=None, counters={}, outcome='error',
                        extra={'error': err})
        return EXIT_ERROR_OR_ABORTED

    if status and 200 <= status < 300:
        counters = body or {}
        if _json_mode:
            _emit_jsonl(current_phase='dry_run_finished', counters=counters,
                        outcome='finished')
        else:
            _emit_text(_color('Dry-run completo. Contagens previstas:', GREEN))
            for k, v in counters.items():
                print(f'  {k}: {v}')
        return EXIT_OK

    _emit_err(f'Dry-run HTTP {status}: {body}')
    if _json_mode:
        _emit_jsonl(current_phase=None, counters={}, outcome='error',
                    extra={'http_status': status})
    return EXIT_ERROR_OR_ABORTED


def run_bootstrap(base_url: str, token: str, scope: str, interval: int,
                  max_wait: int) -> int:
    """
    Dispara bootstrap real e faz polling até outcome != null ou timeout.

    Returns exit code conforme AC8.
    """
    headers = _build_auth_headers(token)
    start_url = f'{base_url.rstrip("/")}/api/clickup/admin/bootstrap-full?scope={scope}'

    # 1. Dispara o job
    status, body, err = _request('POST', start_url, headers)
    if err or not status or status >= 300:
        _emit_err(f'Falha ao disparar bootstrap: status={status} err={err}')
        if _json_mode:
            _emit_jsonl(current_phase=None, counters={}, outcome='error',
                        extra={'error': err or f'http_{status}'})
        return EXIT_ERROR_OR_ABORTED

    job_id = (body or {}).get('job_id')
    estimated_min = (body or {}).get('estimated_duration_min', 0)
    if not job_id:
        _emit_err(f'Resposta sem job_id: {body}')
        return EXIT_ERROR_OR_ABORTED

    if _json_mode:
        _emit_jsonl(current_phase='starting', counters={},
                    outcome=None, extra={'job_id': job_id,
                                          'estimated_duration_min': estimated_min})
    else:
        _emit_text(f'Bootstrap job_id={job_id} iniciado. Estimado: {estimated_min} min',
                   BOLD)

    # 2. Polling loop
    status_url = (f'{base_url.rstrip("/")}/api/clickup/admin/bootstrap-status'
                  f'?job_id={urllib.parse.quote(job_id)}')
    start_ts = time.time()
    consecutive_fails = 0

    while True:
        elapsed = time.time() - start_ts
        if elapsed > max_wait:
            if _json_mode:
                _emit_jsonl(current_phase=None, counters={}, outcome='timeout',
                            extra={'elapsed_s': int(elapsed), 'max_wait_s': max_wait})
            else:
                _emit_text(_color(
                    f'TIMEOUT após {int(elapsed)}s (--max-wait={max_wait}s)', RED))
            return EXIT_TIMEOUT

        time.sleep(interval)

        s_status, s_body, s_err = _request('GET', status_url, headers)
        if s_err or not s_status or s_status >= 300:
            consecutive_fails += 1
            _emit_err(f'Poll falho ({consecutive_fails}/{CONSECUTIVE_FAIL_LIMIT}): '
                      f'status={s_status} err={s_err}')
            if consecutive_fails >= CONSECUTIVE_FAIL_LIMIT:
                if _json_mode:
                    _emit_jsonl(current_phase=None, counters={},
                                outcome='backend_unreachable',
                                extra={'consecutive_fails': consecutive_fails})
                else:
                    _emit_text(_color(
                        f'Backend unreachable após {consecutive_fails} polls falhos.',
                        RED))
                return EXIT_PARTIAL_OR_UNREACHABLE
            continue

        consecutive_fails = 0  # reset
        s_body = s_body or {}
        metadata = s_body.get('metadata') or {}
        current_phase = metadata.get('current_phase')
        counters = metadata.get('counters') or {}
        outcome = metadata.get('outcome')

        if _json_mode:
            _emit_jsonl(current_phase=current_phase, counters=counters,
                        outcome=outcome)
        else:
            elapsed_min = int(elapsed // 60)
            est_remaining_min = max(0, estimated_min - elapsed_min) if estimated_min else 0
            tasks_n = counters.get('tasks_processed') or counters.get('tasks') or 0
            _emit_text(
                f'Phase: {current_phase or "?"} | Tasks: {tasks_n} | '
                f'Elapsed: {elapsed_min}m | Est. remaining: {est_remaining_min}m',
                YELLOW if outcome in (None, 'running') else None
            )

        if outcome in ('finished', 'finished_with_errors', 'error', 'aborted'):
            if not _json_mode:
                if outcome == 'finished':
                    _emit_text(_color('Bootstrap finished.', GREEN))
                elif outcome == 'finished_with_errors':
                    _emit_text(_color(f'Bootstrap finished_with_errors.', YELLOW))
                else:
                    _emit_text(_color(f'Bootstrap {outcome}.', RED))
            # Map outcome → exit code (AC8)
            if outcome == 'finished':
                return EXIT_OK
            if outcome == 'finished_with_errors':
                return EXIT_PARTIAL_OR_UNREACHABLE
            return EXIT_ERROR_OR_ABORTED


# ============================================================
# CLI parser
# ============================================================

def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog='clickup_bootstrap_cli',
        description='CLI bootstrap do ClickUp Mirror (Story E0.S8). '
                    'Dispara endpoint /api/clickup/admin/bootstrap-full e monitora progresso.',
        epilog='Ver docs/RUNBOOK-CLICKUP-MIRROR.md §Bootstrap pra exemplos completos.'
    )
    p.add_argument('--url', required=False, default=os.environ.get('SPALLA_URL'),
                   help='URL base do backend Spalla (ex: https://spalla-prod.railway.app). '
                        'Pode vir de env SPALLA_URL.')
    p.add_argument('--token', required=False, default=os.environ.get('SPALLA_ADMIN_TOKEN'),
                   help='JWT ou API key de auth admin. Pode vir de env SPALLA_ADMIN_TOKEN. '
                        'NUNCA é logado/impresso.')
    p.add_argument('--dry-run', action='store_true',
                   help='Dispara dry_run=true; exibe contagens previstas e sai.')
    p.add_argument('--scope', default='full', choices=['full', 'structure_only'],
                   help='Escopo do bootstrap (default: full).')
    p.add_argument('--json', dest='json_out', action='store_true',
                   help='Saída JSONL em vez de texto (compatível com CI/log Railway).')
    p.add_argument('--interval', type=int, default=DEFAULT_INTERVAL,
                   help=f'Intervalo entre polls em segundos (default: {DEFAULT_INTERVAL}).')
    p.add_argument('--max-wait', type=int, default=DEFAULT_MAX_WAIT,
                   help=f'Tempo máximo total em segundos (default: {DEFAULT_MAX_WAIT} = 2h). '
                        'Exit 124 em timeout.')
    return p


def main(argv: list[str] | None = None) -> int:
    global _json_mode
    parser = _build_parser()
    args = parser.parse_args(argv)
    _json_mode = args.json_out

    # Validação de args obrigatórios (depois do parse pra default por env funcionar)
    if not args.url:
        _emit_err('--url é obrigatório (ou setar env SPALLA_URL).')
        return EXIT_BAD_ARGS
    if not args.token:
        _emit_err('--token é obrigatório (ou setar env SPALLA_ADMIN_TOKEN).')
        return EXIT_BAD_ARGS

    if args.dry_run:
        return run_dry_run(args.url, args.token, args.scope)
    return run_bootstrap(args.url, args.token, args.scope,
                         args.interval, args.max_wait)


if __name__ == '__main__':
    sys.exit(main())
