# RUNBOOK — ClickUp Mirror

Procedimentos operacionais da iniciativa **ClickUp → Spalla Mirror 100% (One-Way Passive)**.

- PRD canônico: `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
- SPEC canônico: `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
- Decisão legacy (`create-milestone` pause): `docs/legacy/create-milestone-pause.md`

---

## §Bootstrap — Carga inicial do workspace Allin

**O que é:** ação one-shot que puxa todo o workspace ClickUp (spaces, folders, lists, tasks, comments, custom fields, time entries, views) e popula as tabelas espelho `god_*` no Supabase Case. Dura 1h30-2h pra workspace Allin (~5k tasks).

**Quando rodar:** apenas DEPOIS de:
1. PRs `#714` (E0.S1 extensions), `#715` (E0.S2 new tables), `#717` (E0.S3 RLS), `#718` (E0.S4 backfill), `#720` (UNIQUE god_task_tags), `#719` (S5 ClickUpClient), `#722` (S6 apply_task_snapshot), `#723` (S7 bootstrap endpoint) mergeados em `develop` e aplicados em prod
2. Janela de manutenção combinada (sem operação intensa no Spalla pelas 2h)
3. `NOTIFY pgrst, 'reload schema';` executado manualmente no Supabase SQL Editor (porque `rpc/exec_sql` não existe — decisão arquitetural documentada em E0.S7)
4. Env vars setadas no Railway: `CLICKUP_API_TOKEN`, `CLICKUP_TEAM_ID`, `SPALLA_URL` (opcional), `SPALLA_ADMIN_TOKEN`

### Pré-requisitos da CLI

- Python 3.10+ no host (laptop do operador) — stdlib-only
- Acesso de rede ao backend prod do Spalla
- Token de auth admin (Bearer JWT ou API key — confirmado: backend usa `check_auth_any` que aceita Bearer)

### Passo 1 — Dry-run obrigatório (≤2min)

Dispara o endpoint com `dry_run=true` pra estimar contagens sem escrever nada:

```bash
python scripts/clickup_bootstrap_cli.py \
  --url https://spalla-prod.railway.app \
  --token "$SPALLA_ADMIN_TOKEN" \
  --dry-run
```

Output esperado (texto):
```
[10:30:00] Disparando dry-run (scope=full)...
[10:30:42] Dry-run completo. Contagens previstas:
  members: 6
  spaces: 4
  folders: 12
  lists: 54
  views: 187
  tasks: 4823
  comments: 12440
  attachments: 891
  time_entries: 2100
  estimated_real_run_duration_min: 95
```

**Validar contagens com Kaique antes do bootstrap real.** Se algum número parecer absurdo (ex: 50k tasks quando o workspace tem ~5k), abortar e investigar.

### Passo 2 — Bootstrap real (1h30-2h)

```bash
python scripts/clickup_bootstrap_cli.py \
  --url https://spalla-prod.railway.app \
  --token "$SPALLA_ADMIN_TOKEN" \
  --json 2>&1 | tee bootstrap-prod-$(date +%Y%m%d).jsonl
```

**Modo `--json` recomendado em prod:** cada poll vira 1 linha JSONL no stdout + tee em arquivo. Permite `tail -f`, parsing incremental, evidência pós-execução.

Cada linha tem schema:
```json
{
  "ts": "2026-05-27T10:30:00.000Z",
  "current_phase": "tasks",
  "counters": {"tasks_processed": 1240, "events_replayed": 1240},
  "outcome": null
}
```

Última linha tem `outcome` em `{'finished', 'finished_with_errors', 'error', 'aborted', 'timeout'}`.

### Passo 3 — Monitorar via Supabase (alternativa à CLI)

Se a CLI travar ou perder conexão, monitorar direto no Supabase SQL Editor:

```sql
SELECT scope_id, last_run_at, events_replayed,
       metadata->>'current_phase' AS phase,
       metadata->>'outcome' AS outcome,
       metadata->'errors' AS errors
FROM god_clickup_sync_state
WHERE scope = 'bootstrap'
ORDER BY last_run_at DESC
LIMIT 5;
```

### Troubleshooting

**Bootstrap travou no meio (sem outcome final por >2h)?**

A thread pode ter morrido (Railway restart, OOM). Não há recovery automático em v1. Marcar como aborted:

```sql
UPDATE god_clickup_sync_state
SET metadata = metadata || '{"outcome": "aborted"}'::jsonb
WHERE scope = 'bootstrap'
  AND scope_id = '<job_id>'
  AND metadata->>'outcome' IS NULL;
```

Depois rodar bootstrap NOVAMENTE (é idempotente — `ON CONFLICT DO UPDATE/NOTHING` em todos os upserts).

**Erro 429 do ClickUp:** o ClickUpClient já tem token bucket (90/min) e backoff exponencial. Se mesmo assim estourar, esperar 1min e rodar novamente — bootstrap é idempotente, vai retomar do ponto.

**Falha numa fase específica:** verificar `god_task_activity_log` com `outcome='error'` e `event_type='bootstrap_phase_error'`:

```sql
SELECT received_at, payload->>'phase' AS phase, error
FROM god_task_activity_log
WHERE outcome = 'error'
  AND source = 'bootstrap'
ORDER BY received_at DESC
LIMIT 20;
```

### Rollback completo (último recurso)

Se quiser zerar o estado e tentar do zero, **na ordem reversa de FK** pra respeitar cascades:

```sql
-- WARNING: destrutivo. Backup recomendado antes.
TRUNCATE TABLE god_clickup_sync_state;
TRUNCATE TABLE god_task_activity_log;
TRUNCATE TABLE god_task_time_entries CASCADE;
TRUNCATE TABLE god_task_attachments CASCADE;
TRUNCATE TABLE god_task_field_values CASCADE;
TRUNCATE TABLE god_task_field_defs CASCADE;
TRUNCATE TABLE god_task_assignees CASCADE;
TRUNCATE TABLE god_task_tag_relations CASCADE;
TRUNCATE TABLE god_task_tags CASCADE;
TRUNCATE TABLE god_task_comments CASCADE;
TRUNCATE TABLE god_task_subtasks CASCADE;
-- god_tasks: cuidado — pode haver tasks criadas localmente
DELETE FROM god_tasks WHERE operon_id IS NOT NULL;
TRUNCATE TABLE god_views CASCADE;
TRUNCATE TABLE god_lists;        -- cuidado: pode haver sprints locais
TRUNCATE TABLE god_folders CASCADE;
-- god_spaces e spalla_members ficam (seed)
```

---

## §Webhook — Registro e health monitor (E1 — pendente)

(Será documentado quando E1 mergear.)

---

## §Reconcile — Cron periódico (E3 — pendente)

(Será documentado quando E3 mergear.)
