---
story_id: E0.S7
epic: EPIC-CLICKUP-MIRROR-E0-schema-bootstrap
title: "Preview gate — Endpoint /api/clickup/admin/bootstrap-full + handler async"
gate_type: preview (pre-implementation)
date: 2026-05-27
reviewer: Quinn (aiox-qa)
status_story: Draft
decision: CONCERNS
---

# QA Gate — E0.S7 Bootstrap Endpoint (PREVIEW)

## Decisão

**CONCERNS** — Story está implementável, mas tem 3 ambiguidades que vão queimar tempo do dev se forem deixadas em aberto. Nenhum bloqueador estrutural; risco brownfield em `14-APP-server.py` é mitigável seguindo as convenções já presentes no arquivo.

Pode prosseguir para implementação **após** ajustes nos itens MEDIUM (5min de edição).

---

## AC binários — verificação (12/12)

| AC | Verificável binariamente? | Comentário |
|----|---------------------------|------------|
| AC1 — 202 + thread imediato | SIM | `_send_json` em `14-APP-server.py:2499` suporta `status=` (default 200). Compatível. |
| AC2 — Auth obrigatória | SIM | `check_auth_any` existe (linha 238). Padrão usado em handlers existentes. |
| AC3 — dry_run sem escrita | SIM | Verificável por `SELECT COUNT(*)` antes/depois. |
| AC4 — scope=structure_only | SIM | Verificável por contagem de `god_task_comments / god_task_time_entries / god_task_attachments`. |
| AC5 — scope=full popula tudo + queue attachments | SIM | Verificável por `download_status='pending'` em `god_task_attachments`. |
| AC6 — Idempotência | SIM | Duas runs consecutivas → mesmas contagens. |
| AC7 — Progress visível | PARCIAL | Ver issue MED-2 sobre `outcome` column vs metadata. |
| AC8 — Graceful degradation | SIM | Try/except por fase. Mas ver MED-3 (mascaramento de erro). |
| AC9 — Sync state com resultado | PARCIAL | Mesmo issue de MED-2 — `outcome` referenciado mas não está no schema PR #715. |
| AC10 — NOTIFY pgrst | SIM | Story já aceita falha graceful. Mas ver HIGH-1 (exec_sql RPC não existe no Case Supabase). |
| AC11 — NÃO registra webhook | SIM | `grep` binário no código entregue. |
| AC12 — Smoke command-center | SIM | `GET /api/clickup/command-center` → 200. |

---

## Issues por severidade

### HIGH

**HIGH-1 — `rpc/exec_sql` provavelmente NÃO existe no Supabase Case (AC10)**

Grep no repo confirma: nenhuma chamada `rpc/exec_sql` em produção. Supabase **não cria essa RPC por padrão** — é uma função SQL custom que precisa ser declarada (`CREATE FUNCTION exec_sql(sql TEXT) ...`) e tem implicações sérias de segurança (execução SQL arbitrária via PostgREST = bypass de RLS se SECURITY DEFINER).

A primeira chamada vai retornar PGRST202 (function not found). Story já mitiga via "log WARN e continue" (AC10) — então não é bloqueador funcional, mas **o resultado prático é que `NOTIFY pgrst, 'reload schema'` nunca vai ser executado** e o objetivo de AC10 (refrescar schema cache do PostgREST) não é atingido.

**Recomendação:**
- Opção A (preferida): adicionar à migration E0.S2 a criação da RPC `exec_sql` com `SECURITY DEFINER` restrita a `service_role` apenas, OU usar a Supabase Management API (`POST api.supabase.com/v1/projects/{ref}/database/query`) com token de keychain — que é o padrão já usado no projeto feed-editorial (ver MEMORY index).
- Opção B (mais simples): remover AC10 da story e mover para um runbook manual "após cada migration nova, rodar NOTIFY pgrst no SQL Editor do Supabase". Bootstrap não precisa fazer isso em runtime.
- Opção C: aceitar que AC10 é best-effort silencioso. Marcar explicitamente no AC: "If RPC unavailable, log WARN — bootstrap proceeds without reload; manual NOTIFY required after E0.S2 migration." Isso é honesto e desmonta a falsa garantia.

### MEDIUM

**MED-1 — Convenção do roteador: `startswith` vs `==`**

Verificado em `14-APP-server.py`:
- `do_POST` mistura ambos. Exemplos `startswith` em produção: `/api/evolution/` (3864), `/api/wa/presence` (4033).
- Exemplos `==`: `/api/clickup/sync-subtasks` (3949), `/api/clickup/webhook` (3953).
- Decisão correta para AC1/AC7: `startswith` (paths levam query string `?dry_run=...` e `?job_id=...`).

**Story está CORRETA** ao usar `startswith` (linhas 165, 170, 258, 264). Sem ação necessária; só registrando que verifiquei contra os handlers reais.

**MED-2 — `outcome` é coluna ou só `metadata.outcome`? (AC7 / AC9 ambíguos)**

PR #715 (E0.S2 migration) cria `god_clickup_sync_state` com apenas: `scope, scope_id, last_synced_at_ms, last_run_at, last_error, events_replayed, metadata JSONB`. **Não existe coluna `outcome`.**

Dev Notes da story (linha 241) reconhece isso e diz "usar `metadata->>'outcome'`". Mas:
- AC7 fala em "`outcome` (`running|finished|error`)" como se fosse field top-level
- AC9 fala em "`outcome` preenchido" — idem
- T2.3 (linha 72) lista `outcome=None` como parâmetro do helper mas não diz onde grava

**Recomendação:** reescrever AC7 e AC9 explicitamente: "`metadata.outcome` em ('running','finished','finished_with_errors','error')". Senão o dev pode tentar criar uma coluna nova `outcome` (mudança de schema fora de escopo) ou o QA pós-implementação vai marcar como FAIL por column not found.

**MED-3 — Graceful degradation pode mascarar problemas reais (AC8)**

A regra "falha numa fase NÃO derruba a próxima" é boa para resiliência, mas combinada com `last_error TEXT` (coluna única, sobrescreve) significa que **só o último erro sobrevive**. Se a fase 3 falhar e a 7 também, só vê-se a 7.

Não há AC para alertar Kaique. Não há entrada em `god_task_activity_log` (que tem partial index `outcome='error'` no PR #715). Bootstrap silenciosamente vira `finished_with_errors` e ninguém olha.

**Recomendação:**
- Adicionar sub-task em T2.5: cada except por fase também faz `INSERT INTO god_task_activity_log` (mesmo que com `task_id=NULL`) com `outcome='error'`, `event_type='bootstrap_phase_error'`, `metadata={phase, error}`. Aproveita o partial index já existente.
- Acumular erros em `metadata.errors[]` (array) em vez de só `last_error` (escalar). Story já carrega `metadata` JSONB — gratuito.

### LOW

**LOW-1 — `daemon=False` em Railway é aceitável mas merece runbook**

Dev Notes (linhas 227, 314-316, 348) já documentam o trade-off:
- Railway dá ~30s graceful shutdown na SIGTERM
- Bootstrap de >30s vai ser cortado, deixando `outcome='running'` órfão
- Recovery é manual via SQL

Spalla roda single-instance. Aceitável. **Sem ação na story**, mas levantar para o time: idealmente E0.S8 (CLI) ou E3 (reconciler) detecta `outcome='running' AND last_run_at < NOW() - INTERVAL '4h'` e marca como `aborted`. Já mencionado nos riscos da story.

**LOW-2 — 8 helpers `_upsert_*` — consistência com AC4 (scope)**

T2.4 lista 9 helpers (`_upsert_members, _upsert_spaces, _upsert_folders, _upsert_lists, _upsert_views, _upsert_field_defs, _upsert_comments, _upsert_time_entries, _queue_attachment`). T2.5 define a sequência de fases.

AC4 diz: scope='structure_only' popula spaces+folders+lists+views, NÃO chama `apply_task_snapshot`, NÃO popula comments/time/attachments.

**Verificar na implementação:** o early-return em T2.5 ("Se `scope == 'structure_only'`: `_upsert_sync_state(..., outcome='finished', ...)`; return") está ANTES de `field_defs`. Isso significa que `god_task_field_defs` **NÃO é populado** em scope=structure_only. AC4 não menciona `god_task_field_defs` explicitamente.

**Recomendação:** decidir se field_defs entra no scope structure_only. Argumento a favor: field_defs é estrutura (definição de coluna), não dado de task. Argumento contra: sem tasks, field_defs sozinho é inútil. Sugiro INCLUIR field_defs no structure_only e mover o early-return para depois da fase 5. Atualizar AC4 conforme.

**LOW-3 — `_send_json` aceita `status=` como kwarg (Risco da story §6 falso-positivo)**

Story §Riscos (linha 353) lista "`_send_json` não suporta status 202 | Média | Baixo". Confirmei na linha 2499: `def _send_json(self, data, status=200)`. **Suporta sim**, kwarg ou posicional. Risco resolvido. T4 (linha 174-175) pode ser removido.

**LOW-4 — Posição exata no roteador**

Story Dev Notes (linha 245-260) referencia "linhas ~3949 e ~3957" e "linha ~3805". Verificado:
- `/api/clickup/command-center` está exatamente em **3805** (correto)
- Entradas clickup em `do_POST`: linhas **3949, 3951, 3953, 3955-3956** (correto)
- `/api/keys/generate` em **3959** (correto)

Endereçamento da story bate com o arquivo real. Sem ajuste.

**LOW-5 — Import `from clickup_bootstrap import run_bootstrap`**

`14-APP-server.py` reside em `app/backend/` (mesma pasta de `clickup_client.py`, `clickup_apply.py`). Import top-level direto funciona se o servidor roda com `cwd=app/backend/` (que é o caso — pid main em `python 14-APP-server.py`). Sem ação.

---

## Convenções verificadas no `14-APP-server.py`

| Convenção | Estado | Observação |
|-----------|--------|------------|
| `ThreadingHTTPServer` em uso | OK (linha 2471) | Suporta bootstrap thread paralela sem conflito |
| `_send_json(data, status=...)` | OK (linha 2499) | Story T3.2 usa corretamente |
| `check_auth_any(self.headers)` | OK (linha 238) | Padrão dos handlers existentes |
| `supabase_request(method, path, body=None)` | OK (linha 223) | Injetar como `_supa_fn` na thread |
| Roteador `do_POST/do_GET`: misturar `==` e `startswith` | OK | Convenção tolerante — usar `startswith` quando há query string |
| Imports locais `from clickup_X import Y` | OK | Já estabelecido para `clickup_client`, `clickup_apply` |

---

## Resumo executivo

**O que está bom (não tocar):**
- AC1-AC6, AC8, AC11, AC12 estão sólidos e binariamente verificáveis
- Convenções de roteamento, handler e _send_json batem com o arquivo real
- Thread arquiteturalmente compatível com ThreadingHTTPServer existente
- Risco brownfield mitigado pelas instruções precisas de linha (3805, 3949, 3959) — todas confirmadas

**O que precisa decisão antes do dev começar (3 itens):**
1. **AC10 + RPC exec_sql** — escolher entre opção A/B/C do HIGH-1 (5min de conversa com Kaique ou autonomia do dev)
2. **AC7/AC9 + outcome** — reescrever para `metadata.outcome` explícito (1 line edit cada)
3. **AC8 + activity_log** — adicionar requisito de INSERT em `god_task_activity_log` por erro (3 linhas em T2.5)

**O que vai bem na implementação (assumindo ajustes acima):**
- ~400 linhas em `clickup_bootstrap.py` standalone
- 2 handlers + 2 entradas de roteador em `14-APP-server.py` (cirúrgico, ~30 linhas)
- 7-8 testes pytest com mocks
- Esforço estimado de 1.5d é realista

---

## Próxima ação

@river (sm): aplicar edits MED-2, MED-3 e decidir HIGH-1 na story.
@dev: aguardar status `Approved` antes de começar (story atual está `Draft`).
