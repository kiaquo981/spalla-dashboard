---
title: "E0.S7 — Endpoint /api/clickup/admin/bootstrap-full + handler async + dry_run + progress"
epic: EPIC-CLICKUP-MIRROR-E0-schema-bootstrap
story_id: E0.S7
status: Ready
date: 2026-05-27
priority: Critical
estimate: 1.5d
author: River (aiox-sm)
---

## Status

Ready

## Executor Assignment

executor: "@dev"
quality_gate: "@qa"
quality_gate_tools: ["pytest", "manual smoke test dry_run=true"]

## Story

**As a** admin do Spalla,
**I want** disparar bootstrap-full via endpoint autenticado e acompanhar progresso,
**so that** o workspace Allin inteiro do ClickUp seja sincronizado em ≤2h sem bloquear a operação normal do servidor.

## Acceptance Criteria

1. **AC1 — 202 + thread imediato:** `POST /api/clickup/admin/bootstrap-full` responde HTTP 202 com `{"job_id": "<uuid>", "started_at": "<ISO>", "estimated_duration_min": <N>}` em ≤500ms; o processamento ocorre em thread background separada e o request thread retorna imediatamente.

2. **AC2 — Auth obrigatória:** Requisição sem `Authorization: Bearer <jwt>` ou sem `X-API-Key` válido recebe HTTP 401 e nenhuma thread é criada.

3. **AC3 — dry_run completa sem escrita:** `POST /api/clickup/admin/bootstrap-full?dry_run=true` percorre todos os passos do SPEC §4.2 (members → spaces → folders → lists → views → field_defs → tasks → comments/time → attachments), retorna contagens previstas em `god_clickup_sync_state.metadata` e finaliza sem criar, atualizar ou deletar nenhuma linha em tabelas `god_*`. Verificado via `SELECT COUNT(*)` antes e depois: contagens idênticas. Duração ≤2min em workspace de staging.

4. **AC4 — scope=structure_only para estrutura apenas:** `POST /api/clickup/admin/bootstrap-full?dry_run=false&scope=structure_only` popula `god_spaces`, `god_folders`, `god_lists`, `god_views` e `god_task_field_defs`, mas não chama `apply_task_snapshot`, não cria linhas em `god_task_comments`, `god_task_time_entries` ou `god_task_attachments`. Field defs são definições de estrutura (não dados de task) e portanto fazem parte do scope de estrutura.

5. **AC5 — scope=full popula tudo + queue de attachments:** `POST /api/clickup/admin/bootstrap-full?dry_run=false&scope=full` popula todas as tabelas do SPEC §4.2 e insere linhas em `god_task_attachments` com `download_status='pending'`. Nenhum byte de attachment é baixado nesta story (worker de download é E2).

6. **AC6 — Idempotência:** Rodar `bootstrap-full` duas vezes consecutivas (dry_run=false, scope=full) produz o mesmo `COUNT(*)` em todas as tabelas `god_*` na segunda execução que na primeira. Os upserts usam `ON CONFLICT DO NOTHING` ou `DO UPDATE` em todas as fases — sem duplicatas.

7. **AC7 — Progress visível:** `GET /api/clickup/admin/bootstrap-status?job_id=<uuid>` retorna HTTP 200 com o objeto atual de `god_clickup_sync_state` para o `job_id` fornecido, incluindo `current_phase` (via `metadata.current_phase`), `metadata.counters`, `last_run_at`, e `metadata.outcome` ∈ `{'running', 'finished', 'finished_with_errors', 'error', 'aborted'}`. Enquanto o bootstrap roda, chamadas repetidas ao endpoint mostram `metadata.current_phase` avançando.

8. **AC8 — Graceful degradation por fase:** Falha em uma fase individual (ex: `_upsert_views` levanta exceção) é logada em `god_clickup_sync_state.last_error` com a fase e mensagem, mas o bootstrap continua para a próxima fase. `metadata.outcome` final é `'finished_with_errors'` se pelo menos uma fase falhou. Nenhuma exception não tratada derruba o servidor principal.

9. **AC8.1 — Erros de fase registrados em activity_log:** Cada falha de fase gera exatamente 1 `INSERT` em `god_task_activity_log` com `event_type='bootstrap_phase_error'`, `source='bootstrap'`, `outcome='error'`, `task_id=NULL`, e payload JSONB contendo `{phase: <nome>, error_msg: <str>, partial_count: <int>}`. Aproveita o partial index `idx_activity_log_errors` (outcome='error') já criado em E0.S2.

10. **AC8.2 — Acúmulo de erros em metadata.errors[]:** `god_clickup_sync_state.metadata.errors` é um array JSONB acumulativo. Cada falha de fase adiciona 1 entry `{phase, error_msg, ts}` ao array. Após N fases com falha, `metadata.errors` contém N entries — não apenas o último erro. `last_error` (coluna escalar) continua sendo atualizado com a última falha (para compatibilidade de queries simples).

11. **AC9 — Sync state com resultado final:** Após conclusão (sucesso ou `finished_with_errors`), a row de `god_clickup_sync_state` com `scope='bootstrap'` e `scope_id=<job_id>` tem `metadata.outcome` preenchido, `last_run_at` atualizado e `metadata.counters` com totais de cada fase. `metadata.outcome` ∈ `{'finished', 'finished_with_errors', 'error', 'aborted'}`.

12. **AC10 — PostgREST reload best-effort:** Bootstrap tenta `NOTIFY pgrst, 'reload schema'` via `rpc/exec_sql` no início da execução (antes de qualquer upsert). Se a RPC não existir (PGRST202 — `exec_sql` não é criada por padrão no Supabase), loga `WARNING 'reload_skipped: rpc/exec_sql not available — recarregar manualmente via Supabase Dashboard'` em `god_clickup_sync_state.metadata.warnings` e continua sem bloquear. O reload manual deve ser feito via Supabase SQL Editor antes de rodar o bootstrap em prod (ver Runbook E0.S8).

13. **AC11 — NÃO registra webhook:** A função `run_bootstrap` não chama `register_webhook()` nem qualquer endpoint de registro de webhook no ClickUp. Um comentário explícito no código documenta que o registro de webhook é responsabilidade do E1. O comando de verificação `grep -n "register_webhook\|clickup.delete_webhook" app/backend/clickup_bootstrap.py` retorna zero linhas.

14. **AC12 — Smoke test command-center:** Após um bootstrap de staging (ou dry_run), `GET /api/clickup/command-center` responde HTTP 200 sem exceções não tratadas.

## CodeRabbit Integration

> **CodeRabbit Integration**: Disabled
>
> CodeRabbit CLI não está habilitado neste repositório.
> Validação de qualidade via processo de review manual + QA gate.

## Tasks / Subtasks

- [ ] T1 — Setup e leitura de contexto
  - [ ] T1.1 — `git fetch upstream && git checkout -b feature/e0-s7-bootstrap-endpoint` a partir de `feature/e0-s5-clickup-client` (E0.S5 mergeada) + confirmar que `app/backend/clickup_client.py` e `app/backend/clickup_apply.py` (E0.S6) existem no branch
  - [ ] T1.2 — Ler `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md` §4 completo (bootstrap §4.1, §4.2, §4.3, §4.4, §4.5)
  - [ ] T1.3 — Ler `app/backend/clickup_client.py` inteiro — entender `get_client()`, `list_tasks()`, `list_comments()`, `list_time_entries()`, `list_custom_fields()`, todos os parâmetros relevantes
  - [ ] T1.4 — Ler `app/backend/clickup_apply.py` inteiro — entender assinatura `apply_task_snapshot(task, source, dry_run=False, _supa_fn=supabase_request, _clickup_fn=None)` e o que retorna em dry_run=True

- [ ] T2 — Criar `app/backend/clickup_bootstrap.py` (~350-450 linhas) (AC1, AC3–AC9, AC11)
  - [ ] T2.1 — Imports: apenas stdlib (`uuid`, `threading`, `datetime`, `os`, `logging`) + imports locais (`clickup_client.get_client`, `clickup_apply.apply_task_snapshot`, helper `supabase_request` de 14-APP-server — importar com cuidado pra não criar circular import; alternativa: injetar `_supa_fn` como parâmetro de `run_bootstrap`)
  - [ ] T2.2 — Constante de fases em ordem: `PHASES = ['members', 'spaces', 'structure', 'views', 'field_defs', 'tasks', 'comments_time', 'attachments_queued']`
  - [ ] T2.3 — Função `_upsert_sync_state(job_id, team_id, dry_run, scope, current_phase, counters, outcome=None, error=None, warnings=None, errors_list=None)` — wrapper para upsert em `god_clickup_sync_state` usando `_supa_fn`; cria row se não existe, atualiza se existe; coluna `scope='bootstrap'`, `scope_id=job_id`; `metadata={'team_id': team_id, 'dry_run': dry_run, 'scope': scope, 'current_phase': current_phase, 'counters': counters, 'outcome': outcome, 'warnings': warnings or [], 'errors': errors_list or []}`. Nota: `outcome` NÃO é coluna escalar — vive inteiramente em `metadata.outcome` (JSONB).
  - [ ] T2.4 — Helpers de upsert por fase (cada um recebe `dry_run: bool` e retorna `int` count upsertado):
    - [ ] `_upsert_members(members, dry_run, _supa_fn)` — upsert em `spalla_members` por `id` (campo ClickUp `user.id`)
    - [ ] `_upsert_spaces(spaces, dry_run, _supa_fn)` — upsert em `god_spaces` por `id`
    - [ ] `_upsert_folders(folders, space_id, dry_run, _supa_fn)` — upsert em `god_folders` por `clickup_folder_id`
    - [ ] `_upsert_lists(lists, space_id, folder_id, dry_run, _supa_fn)` — upsert em `god_lists` por `clickup_list_id`
    - [ ] `_upsert_views(views, parent_type, parent_id, dry_run, _supa_fn)` — upsert em `god_views` por `clickup_view_id`
    - [ ] `_upsert_field_defs(defs, list_id, dry_run, _supa_fn)` — upsert em `god_task_field_defs` por `(list_id, field_id)`
    - [ ] `_upsert_comments(comments, task_id, dry_run, _supa_fn)` — upsert em `god_task_comments` por `clickup_comment_id`
    - [ ] `_upsert_time_entries(entries, task_id, dry_run, _supa_fn)` — upsert em `god_task_time_entries` por `clickup_entry_id`
    - [ ] `_queue_attachment(att, task_id, dry_run, _supa_fn)` — upsert em `god_task_attachments` por `clickup_attachment_id` com `download_status='pending'`
  - [ ] T2.5 — Função principal `run_bootstrap(team_id, dry_run, scope, job_id, _supa_fn)`:
    - [ ] Inicializar `counters = {}`, `metadata_errors = []`, criar row em `god_clickup_sync_state` com `metadata.outcome='running'`
    - [ ] T2.5a — Tentar reload PostgREST (AC10 best-effort): `_supa_fn('POST', 'rpc/exec_sql', {'sql': "NOTIFY pgrst, 'reload schema';"})`. Em caso de falha (qualquer exceção ou resposta com PGRST202), logar `WARNING 'reload_skipped: rpc/exec_sql not available — recarregar manualmente via Supabase Dashboard'` e adicionar entry em `metadata.warnings`; NÃO bloquear.
    - [ ] Fase 1: `members` via `get_client().get_team(team_id)['members']` → `_upsert_members`; `counters['members'] = count`; `_upsert_sync_state(..., current_phase='spaces', ...)`
    - [ ] Fase 2: `spaces` via `get_client().list_spaces(team_id)` → `_upsert_spaces`
    - [ ] Fase 3: loop por space → `list_folders` + `list_folderless_lists` + `list_lists(folder_id)` → `_upsert_folders` + `_upsert_lists`; checkpoint `current_phase='views'`
    - [ ] Fase 4: loop por parents (spaces + folders + lists) → `list_views` → `_upsert_views`; checkpoint `current_phase='field_defs'`
    - [ ] Fase 5: loop por lists → `list_custom_fields` → `_upsert_field_defs`; checkpoint `current_phase='tasks'`
    - [ ] Se `scope == 'structure_only'`: `_upsert_sync_state(..., metadata.outcome='finished', ...)`; return  ← early-return DEPOIS de field_defs (LOW-6)
    - [ ] Fase 6: loop por lists → paginação `list_tasks(list_id, page=p, include_closed=True, subtasks=True)` até retornar vazio → `apply_task_snapshot(t, source='bootstrap', dry_run=dry_run, _supa_fn=_supa_fn)`; incrementa `counters['tasks']`; checkpoint a cada 500 tasks
    - [ ] Fase 7: loop por tasks com `operon_id` → `list_comments` + `list_time_entries` → `_upsert_comments` + `_upsert_time_entries`; checkpoint `current_phase='attachments_queued'`
    - [ ] Fase 8: loop por tasks → para cada `att` em `task.get('attachments', [])` → `_queue_attachment`; counters['attachments'] incrementa
    - [ ] NOTA EXPLÍCITA no código (AC11): `# Webhook registration is intentionally NOT done here. # That is the responsibility of Epic E1 (feature/e0-s1 → e1-webhook). # See: docs/epics/EPIC-CLICKUP-MIRROR-E1-webhook-hmac.md`
    - [ ] Chamar `_upsert_sync_state(..., metadata.outcome='finished', ...)` ao final
    - [ ] T2.5b — Cada fase envolvida em `try/except Exception as e` (AC8/AC8.1/AC8.2): (1) logar erro; (2) `counters['errors'] += 1`; (3) `_upsert_sync_state(..., error=str(e), ...)`; (4) `_supa_fn('POST', 'god_task_activity_log', {'event_type': 'bootstrap_phase_error', 'source': 'bootstrap', 'outcome': 'error', 'task_id': None, 'metadata': {'phase': phase_name, 'error_msg': str(e), 'partial_count': counters.get(phase_name, 0)}})` — se dry_run=False; (5) `metadata_errors.append({'phase': phase_name, 'error_msg': str(e), 'ts': datetime.utcnow().isoformat()})`; **continuar** para próxima fase
    - [ ] Ao terminar: se `counters.get('errors', 0) > 0` → `metadata.outcome='finished_with_errors'`, caso contrário `metadata.outcome='finished'`; gravar `metadata.errors = metadata_errors`

- [ ] T3 — Editar `app/backend/14-APP-server.py` — adicionar 2 handlers + roteamento (AC1, AC2, AC7)
  - [ ] T3.1 — No topo do arquivo, próximo dos outros imports de módulos locais: `import threading` (verificar se já existe) + `from clickup_bootstrap import run_bootstrap`
  - [ ] T3.2 — Adicionar método `_handle_clickup_admin_bootstrap_full(self)` na classe handler:
    ```python
    def _handle_clickup_admin_bootstrap_full(self):
        """POST /api/clickup/admin/bootstrap-full — Async bootstrap of ClickUp workspace"""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_error(401, 'Unauthorized')
            return
        from urllib.parse import urlparse, parse_qs
        qs = parse_qs(urlparse(self.path).query)
        dry_run = qs.get('dry_run', ['false'])[0].lower() == 'true'
        scope = qs.get('scope', ['full'])[0]
        if scope not in ('full', 'structure_only'):
            self._send_error(400, 'scope must be full or structure_only')
            return
        team_id = os.environ.get('CLICKUP_TEAM_ID', '')
        if not team_id:
            self._send_error(500, 'CLICKUP_TEAM_ID not configured')
            return
        import uuid as _uuid
        job_id = str(_uuid.uuid4())
        started_at = datetime.now(timezone.utc).isoformat()
        estimated_min = 90  # heuristic; dry_run is <2min
        if dry_run:
            estimated_min = 2
        elif scope == 'structure_only':
            estimated_min = 5
        # Respond 202 before spawning thread (AC1)
        self._send_json({'job_id': job_id, 'started_at': started_at,
                         'estimated_duration_min': estimated_min}, status=202)
        # Spawn background thread (daemon=False so thread finishes even if request ends)
        t = threading.Thread(
            target=run_bootstrap,
            args=(team_id, dry_run, scope, job_id, supabase_request),
            daemon=False,
            name=f'bootstrap-{job_id[:8]}',
        )
        t.start()
    ```
  - [ ] T3.3 — Adicionar método `_handle_clickup_admin_bootstrap_status(self)`:
    ```python
    def _handle_clickup_admin_bootstrap_status(self):
        """GET /api/clickup/admin/bootstrap-status?job_id=<uuid>"""
        auth = check_auth_any(self.headers)
        if not auth:
            self._send_error(401, 'Unauthorized')
            return
        from urllib.parse import urlparse, parse_qs
        qs = parse_qs(urlparse(self.path).query)
        job_id = qs.get('job_id', [None])[0]
        if not job_id:
            self._send_error(400, 'job_id required')
            return
        rows = supabase_request('GET',
            f"god_clickup_sync_state?scope=eq.bootstrap&scope_id=eq.{job_id}&select=*",
            None)
        if not rows:
            self._send_error(404, f'job_id {job_id} not found')
            return
        self._send_json(rows[0])
    ```
  - [ ] T3.4 — No roteador `do_POST` (próximo à linha ~3957, após as entradas de `clickup`), adicionar:
    ```python
    elif self.path.startswith('/api/clickup/admin/bootstrap-full'):
        self._handle_clickup_admin_bootstrap_full()
    ```
  - [ ] T3.5 — No roteador `do_GET` (próximo à linha ~3805 onde está `/api/clickup/command-center`), adicionar:
    ```python
    elif self.path.startswith('/api/clickup/admin/bootstrap-status'):
        self._handle_clickup_admin_bootstrap_status()
    ```

- [x] T4 — `_send_json` com status 202 (verificado pelo gate QA) (AC1)
  - [x] Confirmado via gate QA (linha 2499 do servidor): `def _send_json(self, data, status=200)` — aceita `status=` como kwarg. Usar `self._send_json({...}, status=202)` diretamente em T3.2. Sem ação adicional.

- [ ] T5 — Testes unitários `tests/test_clickup_bootstrap.py` (~150-200L) (AC1–AC9, AC11)
  - [ ] T5.1 — Setup: mock de `supabase_request` que captura chamadas em lista; mock de `get_client()` retornando stub com métodos que retornam listas fixas (2 spaces, 1 folder, 3 lists, 5 tasks em 1 página)
  - [ ] T5.2 — `test_bootstrap_dry_run_no_writes`: chama `run_bootstrap(team_id, dry_run=True, scope='full', job_id='test-123', _supa_fn=mock_supa)` e verifica que mock não recebeu nenhuma chamada `POST`/`PATCH`/`DELETE` para tabelas `god_*` (somente GETs e upserts de `god_clickup_sync_state`)
  - [ ] T5.3 — `test_bootstrap_scope_structure_only`: scope='structure_only' → mock não recebeu chamadas para `god_task_comments`, `god_task_time_entries`, `god_task_attachments`
  - [ ] T5.4 — `test_bootstrap_scope_full_queues_attachments`: scope='full' → mock recebeu chamada de upsert em `god_task_attachments` com `download_status='pending'`
  - [ ] T5.5 — `test_bootstrap_idempotent_counter`: chamar `run_bootstrap` duas vezes com mesmo `job_id` distinto e verificar que `counters['tasks']` é igual nas duas runs (mock retorna mesmas listas)
  - [ ] T5.6 — `test_bootstrap_graceful_degradation`: mock de `_upsert_views` levanta `RuntimeError`; bootstrap continua; `metadata.outcome='finished_with_errors'` salvo na sync_state; mock recebeu chamada de INSERT em `god_task_activity_log` com `outcome='error'` e `event_type='bootstrap_phase_error'` (AC8/AC8.1)
  - [ ] T5.7 — `test_bootstrap_errors_accumulate`: duas fases falham (ex: views + comments); verificar que `metadata.errors` contém 2 entries no payload final do `_upsert_sync_state` (AC8.2)
  - [ ] T5.8 — `test_bootstrap_no_webhook_registration`: verificar que `run_bootstrap` não chama nenhuma função cujo nome contenha 'webhook' ou 'register' em seu argumento de URL (AC11)
  - [ ] T5.9 — `test_bootstrap_status_state_created`: após `run_bootstrap`, verificar que mock recebeu pelo menos 1 chamada POST para `god_clickup_sync_state` com `scope='bootstrap'` e `scope_id=job_id`
  - [ ] T5.10 — `test_bootstrap_reload_skip_does_not_block`: mock de `_supa_fn` para `rpc/exec_sql` levanta exceção; verificar que bootstrap completa normalmente e `metadata.warnings` contém entry com 'reload_skipped' (AC10)

- [ ] T6 — Executar testes e corrigir falhas
  - [ ] `cd app/backend && python -m pytest tests/test_clickup_bootstrap.py -v` passa com 10/10+

- [ ] T7 — Smoke test manual em dev (se disponível) (AC1, AC12)
  - [ ] `curl -X POST "http://localhost:8000/api/clickup/admin/bootstrap-full?dry_run=true" -H "X-API-Key: <key>"` → HTTP 202 com job_id
  - [ ] Aguardar ~10s e chamar `/api/clickup/admin/bootstrap-status?job_id=<uuid>` → phase avançando
  - [ ] `GET /api/clickup/command-center` → HTTP 200

- [ ] T8 — Revisão final e branch prep
  - [ ] Verificar ausência de `print()` de debug não intencional em `clickup_bootstrap.py`
  - [ ] Confirmar que nenhum secret/token está hardcoded em nenhum arquivo novo
  - [ ] Commit, push para origin, PR same-repo para upstream/develop

## Dev Notes

### Contexto geral

Esta story cria o endpoint de bootstrap da iniciativa "ClickUp → Spalla Mirror 100% (One-Way Passive)". É a story de maior superfície do épico E0: mexe em `14-APP-server.py` (o servidor principal) e cria um novo módulo Python standalone.

**Épico E0 — sequenciamento:**
- E0.S1 (extensões god_tasks etc) + E0.S2 (8 tabelas novas) + E0.S3 (RLS) + E0.S4 (backfill) + E0.S5 (ClickUpClient) + E0.S6 (apply_task_snapshot) — todas devem estar mergeadas antes de começar esta story.
- Esta story (E0.S7) bloqueia: E0.S8 (CLI), E1 (registro de webhook), E3 (reconcile).

### Arquivos principais

| Arquivo | Ação | Contexto |
|---------|------|---------|
| `app/backend/clickup_bootstrap.py` | Criar (~400L) | Módulo Python standalone; stdlib-only |
| `app/backend/14-APP-server.py` | Editar (2 handlers + 2 entradas de rota) | Servidor principal — cuidado com indentação e posição no roteador |
| `tests/test_clickup_bootstrap.py` | Criar (~180L) | Mock ClickUpClient + mock supabase_request |

### Restrições técnicas (herdadas de E0.S5)

- **Python stdlib-only** — zero dependências externas em `clickup_bootstrap.py`
- **Thread background:** `threading.Thread(daemon=False)` — `daemon=False` é crítico para que o thread finalize mesmo se o worker Railway for interrompido antes do fim (o processo espera threads não-daemon)
- `supabase_request` é uma função global em `14-APP-server.py` — injetar como `_supa_fn` para testabilidade (mesma decisão de E0.S6)
- `get_client()` de `clickup_client.py` é singleton thread-safe (double-checked locking implementado em E0.S5)

### ThreadingHTTPServer — implicações

O servidor usa `ThreadingHTTPServer` (já em produção). Cada request HTTP já roda em thread separado. A thread de bootstrap é adicional a isso — sem conflito arquitetural. O risk de `daemon=False` é: se Railway enviar SIGTERM, Python aguarda threads ativas terminarem; se bootstrap estiver na metade, pode causar timeout de shutdown. Mitigação: Railway tem 30s de graceful shutdown (padrão) — suficiente para um checkpoint. Documentar no runbook (sem bloquear a story).

### god_clickup_sync_state — schema

```
scope TEXT PK parte 1  ('bootstrap' nesta story)
scope_id VARCHAR(50) PK parte 2  (job_id UUID como string)
last_synced_at_ms BIGINT DEFAULT 0
last_run_at TIMESTAMPTZ
last_error TEXT
events_replayed INT DEFAULT 0
metadata JSONB  (progress detalhado: team_id, dry_run, scope, current_phase, counters)
```

O campo `outcome` NÃO existe como coluna escalar em `god_clickup_sync_state`. O PR #715 (E0.S2) cria a tabela com: `scope, scope_id, last_synced_at_ms, last_run_at, last_error, events_replayed, metadata JSONB`. Todo o estado de progresso do bootstrap vive em `metadata`: `metadata.outcome`, `metadata.current_phase`, `metadata.counters`, `metadata.errors[]`, `metadata.warnings[]`. ACs que referenciam `outcome` se referem sempre a `metadata.outcome`. Nunca tentar criar coluna `outcome` separada — fora de escopo desta story.

### Roteador do servidor — onde inserir

No `do_POST` de `14-APP-server.py`, as entradas ClickUp ficam entre as linhas ~3949 e ~3957:
```python
elif self.path == '/api/clickup/sync-subtasks':
    ...
elif self.path == '/api/clickup/import-all':
    ...
elif self.path == '/api/clickup/webhook':
    ...
elif re.match(r'^/api/clickup/push/(.+)$', self.path):
    ...
```
Adicionar a nova entrada **antes** da entrada de `/api/keys/generate` (linha ~3959). Usar `startswith` porque o path pode ter query string:
```python
elif self.path.startswith('/api/clickup/admin/bootstrap-full'):
    self._handle_clickup_admin_bootstrap_full()
```

No `do_GET`, adicionar próximo à linha ~3805 onde está `/api/clickup/command-center`:
```python
elif self.path.startswith('/api/clickup/admin/bootstrap-status'):
    self._handle_clickup_admin_bootstrap_status()
```

### Importação de run_bootstrap em 14-APP-server.py

`14-APP-server.py` usa padrão de imports locais por `import` direto (ex: `from clickup_client import get_client` foi adicionado em E0.S5). Adicionar no topo do arquivo, próximo dos outros imports locais:
```python
import threading  # verificar se já existe no arquivo antes de adicionar
from clickup_bootstrap import run_bootstrap
```

Se `threading` já existe no arquivo (verificar com grep), não duplicar.

### Sequência do bootstrap (SPEC §4.2 simplificada)

```
1. members      → spalla_members (upsert por user.id)
2. spaces       → god_spaces
3. folders      → god_folders (por space)
4. lists        → god_lists (folderless + in-folder)
   checkpoint: 'views'
5. views        → god_views (por space + folder + list)
   checkpoint: 'field_defs'
6. field_defs   → god_task_field_defs (por list)  ← faz parte da ESTRUTURA, não de task data
   checkpoint: 'tasks'
   [SE scope='structure_only': finish aqui]  ← early-return DEPOIS de field_defs (LOW-6)
7. tasks        → via apply_task_snapshot (paginação batch=100, loop até vazio)
   checkpoint: 'comments_time'
8. comments     → god_task_comments (por task)
   time_entries → god_task_time_entries (por task)
   checkpoint: 'attachments_queued'
9. attachments  → god_task_attachments (status='pending', sem download)
   [NÃO registra webhook — E1 faz isso]
finish
```

**Nota LOW-6:** field_defs foram deliberadamente movidos para antes do early-return de `scope=structure_only`. Rationale: `god_task_field_defs` são definições de schema de campos (o que existe, não dados de tasks) — pertencem à estrutura. Sem elas, scope=structure_only produz tabela de listas sem metadado de campos, tornando o resultado menos útil para inspeção e futuras migrações.

### Nota sobre NOTIFY pgrst (AC10 — best-effort)

O SPEC §4.2 não inclui `NOTIFY pgrst` explicitamente, mas é necessário pois o bootstrap ocorre após migrations E0.S1/S2 e o PostgREST pode estar com schema cache das tabelas antigas.

**Decisão (HIGH-1 do gate QA):** `rpc/exec_sql` NÃO existe no Supabase Case por padrão (confirmado via grep no repo: zero usos). Criar essa RPC implicaria `SECURITY DEFINER` com execução SQL arbitrária — risco de bypass RLS inaceitável para v1.

Portanto AC10 é implementado como best-effort honesto:
```python
try:
    _supa_fn('POST', 'rpc/exec_sql', {'sql': "NOTIFY pgrst, 'reload schema';"})
except Exception:
    logger.warning('reload_skipped: rpc/exec_sql not available — recarregar manualmente via Supabase Dashboard')
    # gravar em metadata.warnings
```

**Ação obrigatória antes do bootstrap em prod:** rodar manualmente no Supabase SQL Editor:
```sql
NOTIFY pgrst, 'reload schema';
```
Esta instrução constará no Runbook da E0.S8 como pré-requisito de bootstrap.

### Race com webhook (risco documentado)

Se E1 for executado antes de E0.S7 e o webhook for registrado manualmente, bootstrap e webhook podem rodar concorrentes. Mitigação v1: bootstrap detecta `god_clickup_webhooks.status='active'` no início e loga um WARN (não aborta — Kaique pode querer continuar). A decisão de abortar fica para o operador.

### Orphan job recovery (risco documentado)

Thread com `daemon=False` sobrevive ao request HTTP, mas morre se o processo Railway restartar. Nesse caso, `god_clickup_sync_state` fica com `outcome='running'` para sempre. Recovery manual: `UPDATE god_clickup_sync_state SET metadata = metadata || '{"outcome":"aborted"}' WHERE scope='bootstrap' AND scope_id='<uuid>'`. Cron de cleanup automático é E3.

### Rollback

`git revert <SHA>` desfaz os dois arquivos novos e as edições em `14-APP-server.py`. Em produção, para abortar um bootstrap em execução: o processo Python não tem kill de thread nativo (threads Python não são canceláveis), mas o job pode ser marcado como abortado via SQL acima. Se necessário parar o processo: `railway logs` para encontrar o PID e `kill -TERM <pid>` (graceful) ou aguardar timeout do Railway.

### Testing

- Framework: `pytest` (já em uso no projeto, ver `tests/test_clickup_client.py` de E0.S5)
- Localização dos testes: `tests/test_clickup_bootstrap.py`
- Padrão de mock: injeção de dependência via `_supa_fn` (mesma estratégia de E0.S6)
- Mock do ClickUpClient: substituir `get_client()` via `monkeypatch` ou instanciar diretamente uma classe stub
- Não usar pytest-asyncio (stdlib-only, sem async)
- `pytest tests/test_clickup_bootstrap.py -v` deve passar localmente antes de abrir PR

## Dependências

**Todas devem estar mergeadas antes de começar implementação:**
- E0.S2 — tabelas `god_clickup_sync_state`, `god_folders`, `god_task_attachments`, `god_task_time_entries`, `god_views`, `god_task_assignees`, `god_task_field_defs`, `spalla_members`
- E0.S3 — RLS nas tabelas novas (service_role pode inserir)
- E0.S5 — `app/backend/clickup_client.py` com `get_client()` e todos os domain methods (`list_tasks`, `list_comments`, `list_time_entries`, `list_custom_fields`, `list_views`, etc.)
- E0.S6 — `app/backend/clickup_apply.py` com `apply_task_snapshot(task, source, dry_run, _supa_fn, _clickup_fn)`

**Esta story bloqueia:**
- E0.S8 — CLI script `scripts/clickup_bootstrap_cli.py` (chama `run_bootstrap` diretamente)
- E1 — Registro de webhook (deve rodar APÓS bootstrap terminar)
- E3 — Reconciler (usa `apply_task_snapshot` do mesmo módulo; bootstrap valida que a função funciona em escala)

## Riscos

| Risco | Probabilidade | Impacto | Mitigação |
|-------|--------------|---------|-----------|
| Thread morre sem completar (Railway restart) | Média | Médio | Idempotência — basta re-rodar; orphan job fica com `outcome='running'`; cron cleanup E3 |
| Workspace cresceu >4h de duração | Baixa | Médio | `dry_run=true` primeiro para medir; se >2h, rodar `scope=structure_only` separado |
| Race com webhook registrado manualmente | Baixa | Baixo | WARN no log se `god_clickup_webhooks.status='active'` detectado; não aborta |
| Rate limit ClickUp durante bootstrap | Alta | Médio | Token bucket 90/min do ClickUpClient (E0.S5) cuida automaticamente |
| Memória: 5k tasks em RAM | Baixa | Médio | Paginação batch=100 garante ≤100 tasks em memória por vez (Railway 512MB) |

## Runbook E0.S8 — Pré-requisito de bootstrap em prod

Antes de executar o bootstrap em produção (via CLI E0.S8 ou via endpoint diretamente), rodar manualmente no Supabase SQL Editor do projeto Case:

```sql
NOTIFY pgrst, 'reload schema';
```

Motivo: `rpc/exec_sql` não existe no Supabase Case (AC10 best-effort). O bootstrap tenta e loga WARNING se não encontrar, mas o reload não ocorre. Sem isso, PostgREST pode servir schema cache desatualizado das tabelas E0.S2 nas primeiras requisições pós-bootstrap.

## Change Log

| Date | Version | Description | Author |
|------|---------|-------------|--------|
| 2026-05-27 | 1.0 | Story criada — E0.S7 bootstrap endpoint | River (aiox-sm) |
| 2026-05-27 | 1.1 | Correções HIGH-1/MED-2/MED-3/LOW-6 após gate QA round 1: AC10 best-effort, AC7/AC9 metadata.outcome explícito, AC8.1/AC8.2 activity_log + errors[], AC4 field_defs em structure_only, risco _send_json removido | River (aiox-sm) |
