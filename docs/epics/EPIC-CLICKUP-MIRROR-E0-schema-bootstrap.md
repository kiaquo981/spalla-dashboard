# Épico E0 — Schema + Bootstrap inicial

- **ID:** EPIC-CLICKUP-MIRROR-E0-2026-05-26
- **Data:** 2026-05-26
- **Autor:** Bob (Strategist) / aiox-pm
- **Status:** Pronto para `@sm *create-next-story`
- **Dependências:** Nenhuma (este é o épico fundacional)
- **Companion docs:**
  - PRD §2.1, §5.1, §5.2, §5.3, §11 (D-6) — `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
  - SPEC §2, §4, §11, §13 — `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
  - Gate PO v2 §findings §2.1, I-13/I-13b/I-14/I-18 — `docs/gates/PO-GATE-CLICKUP-MIRROR-V2-2026-05-26.md`
- **Iniciativa:** ClickUp → Spalla Mirror 100% (One-Way Passive)

---

## 1. Resumo executivo

Aprontar o **alicerce** do espelho ClickUp no Spalla: 5 migrations que estendem tabelas existentes (`god_tasks`, `god_task_comments`, etc.) e criam 8 tabelas novas (`god_folders`, `god_task_assignees`, `god_task_attachments`, `god_task_time_entries`, `god_task_activity_log`, `god_clickup_webhooks`, `god_clickup_sync_state`, `god_views`), seguido de um **bootstrap inicial one-shot** que puxa o workspace Allin inteiro do ClickUp (spaces, folders, lists, tasks, comments, attachments, custom fields, views, members, tags) e popula essas tabelas em ≤2h.

Depois deste épico, o Spalla tem o schema completo e está **espelhando o ClickUp no dia 1** — antes do webhook ficar online (E1). É o épico mais crítico porque tudo depende dele.

**Sem rede:** se schema falhar, todos os épicos seguintes ficam bloqueados. Migrations aditivas + `IF NOT EXISTS` + dry-run obrigatório do bootstrap mitigam.

## 2. Escopo

### IN
- 5 migrations idempotentes (extensions + new tables + RLS + backfill + indexes)
- Módulo `clickup_client.py` read-only (GET only) com token bucket 90/min + backoff exponencial
- Endpoint `POST /api/clickup/admin/bootstrap-full` com modos `dry_run` e `scope` (`full`/`structure_only`)
- Função `apply_task_snapshot()` compartilhada — base para webhook (E1) e reconciler (E3)
- Progress tracking via `god_clickup_sync_state(scope='bootstrap')`
- Backfill `responsavel TEXT` → `god_task_assignees` (M:N)
- CLI script `scripts/clickup_bootstrap_cli.py` para rodar one-shot

### OUT
- Registro do webhook no ClickUp (fica em E1 — só após bootstrap terminar)
- Handlers de eventos webhook (E1)
- Reconciler 15min (E3)
- Download real dos anexos — bootstrap apenas **enfileira** com `download_status='pending'`; worker que baixa é E2
- Frontend (E5)
- Render visual de views (out-of-scope v1, conforme PRD §7)

## 3. Pré-requisitos

- Acesso de admin ao projeto Supabase Case (`knusqfbvhsqworzyhvip`)
- Token ClickUp válido em `CLICKUP_API_TOKEN` com permissão de leitura no workspace Allin
- `CLICKUP_TEAM_ID` definido em env
- Janela de manutenção agendada com Mariza (recomendação D-6 do PRD: 2-3h em fim de expediente ou fim de semana — bootstrap roda 1h30-2h e operação fica em "limbo" durante)
- Confirmar com Heitor/Hugo: Python `>=3.10` no Railway (precisa pra `apscheduler` futuro em E3 e features modernas)

## 4. Requisitos funcionais cobertos

**Do PRD v2:**
- RF-01..06 (extensões em tabelas existentes)
- RF-10..17 (8 tabelas novas)
- RF-20..28 (bootstrap inicial completo, dry-run, idempotência, progress)
- RF-27 (rate limit ClickUp respeitado via token bucket)
- RNF-3 (bootstrap ≤2h), RNF-6 (rate limit), RNF-8 (RLS), RNF-9 (migrations idempotentes)

**Não cobertos aqui (vão pra outros épicos):**
- RF-30..32 (HMAC, dedupe, activity log no momento de webhook IN) — E1
- RF-33..37 (handlers de eventos) — E1, E2
- RF-40..43 (auto-registro webhook) — E1
- RF-50..56 (reconciler) — E3

## 5. Critérios de aceite

### Do PRD §10 cobertos por este épico
- **AC-6** — Bootstrap inicial completa workspace Allin (≥X tasks, ≥Y lists, ≥Z folders — números medidos no dry-run) em ≤2h sem erro.
- **AC-10** (parcial) — Token bucket compartilhado bootstrap + reconcile respeita 90/min do ClickUp; rate de erro 429 = 0 durante bootstrap.

### Específicos do épico
- **AC-E0.1** — `dry_run=true` retorna JSON com contagens previstas (members, spaces, folders, lists, views, tasks, comments, attachments, time_entries, estimated_real_run_duration_min) **sem escrever em nenhuma tabela `god_*`**.
- **AC-E0.2** — Rodar `bootstrap-full` 2× consecutivas produz mesmo estado final (idempotência via `ON CONFLICT DO UPDATE` em todos os upserts).
- **AC-E0.3** — Backfill `responsavel TEXT` → `god_task_assignees` cobre ≥95% das tasks com `responsavel IS NOT NULL` (sample audit pós-migration). Tasks órfãs ficam com `responsavel TEXT` válido até dev mapear manualmente.
- **AC-E0.4** — Migration roda com `god_tasks` em produção (X linhas atuais) sem timeout do Supabase. Confirmado via janela de manutenção + `ADD COLUMN IF NOT EXISTS` (zero rewrite).
- **AC-E0.5** — RLS ativo em todas as 8 tabelas novas: leitura `authenticated`, escrita `service_role` (testado via cliente anon vs service).
- **AC-E0.6** — Progress visível: durante bootstrap, `GET /api/admin/clickup/health` mostra contadores incrementando (`events_replayed`, `last_run_at` como heartbeat).

## 6. Stories sugeridas (8 stories — @sm expande depois)

| # | Título | Objetivo de 1 linha |
|---|--------|----------------------|
| E0.S1 | Migration 1: extensões aditivas em god_tasks/comments/subtasks/checklist/tags/deps | Aplicar RF-01..06 com `ADD COLUMN IF NOT EXISTS` + índices novos |
| E0.S2 | Migration 2: criar 8 tabelas novas (folders, assignees, attachments, time_entries, activity_log, webhooks, sync_state, views) | DDL completo de RF-10..17 com FKs e CHECKs |
| E0.S3 | Migration 3: RLS em todas as tabelas novas | Policies `authenticated SELECT` + `service_role INSERT/UPDATE/DELETE` |
| E0.S4 | Migration 4: backfill responsavel → god_task_assignees | Name-match LOWER + validação de cobertura ≥95% |
| E0.S5 | ClickUpClient read-only com token bucket + backoff | Wrapper Python GET-only para todos os endpoints v2 que bootstrap usa |
| E0.S6 | apply_task_snapshot(t, source) compartilhada | Função core que webhook+reconcile+bootstrap usam pra escrever god_tasks idempotente |
| E0.S7 | Endpoint /api/clickup/admin/bootstrap-full + dry_run + progress | Handler async com checkpoint em `god_clickup_sync_state(scope='bootstrap')` |
| E0.S8 | CLI script scripts/clickup_bootstrap_cli.py + dogfood execution | Comando one-shot pra dry-run e real, com output formatado |

## 7. Definition of Done do épico

- [ ] 5 migrations aplicadas em prod (Case Supabase `knusqfbvhsqworzyhvip`) sem erro
- [ ] Rollback documentado para cada migration (DROP COLUMN / DROP TABLE específicos — ver §9)
- [ ] `dry_run=true` rodado e contagens validadas com Kaique/Mariza antes do real
- [ ] `bootstrap-full` rodado em prod em ≤2h sem erro 429
- [ ] Sample audit: 10 tasks aleatórias do ClickUp → comparar campos em `god_tasks` (status, assignees, due_date, custom fields) → divergência <1%
- [ ] RLS testado: client anon não consegue INSERT; client service_role consegue
- [ ] `god_clickup_sync_state(scope='bootstrap')` mostra status `finished` + `events_replayed` realista
- [ ] Backfill cobertura ≥95% das tasks com `responsavel IS NOT NULL`
- [ ] Documentação: nota no SQL da migration nova de `god_views` esclarecendo que **não confunde com** `sql/migrations/08-SQL-god-views-v2.sql` (que cria PostgreSQL VIEWS `vw_*` auxiliares, não tabela) — endereça I-13b do gate PO

## 8. Riscos específicos

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| Rate limit ClickUp estoura no bootstrap | Alta | Médio | Token bucket 90/min + backoff exponencial + lote 100 |
| Migration `ALTER god_tasks` lenta com muitas linhas | Média | Alto | `ADD COLUMN IF NOT EXISTS` (nullable, sem rewrite) + janela manutenção |
| Bootstrap leva >2h (workspace cresceu mais que estimado) | Média | Médio | Dry-run primeiro estima duração; se >2h, dividir por scope (`structure_only` primeiro, depois full) |
| Backfill name-match falha (Maria ≠ Maria Silva) | Média | Baixo (I-18) | Validação pós-backfill conta órfãs; ≥95% cobertura aceita; resto fica em `responsavel TEXT` original |
| Bootstrap interrompido no meio (timeout HTTP, restart Railway) | Média | Médio | Idempotência (RF-24) — basta rodar de novo; `sync_state.metadata` guarda último checkpoint |
| Confusão dev "god_views (tabela) vs vw_* (PostgreSQL views)" | Baixa | Baixo (I-13b) | Comentário SQL explícito no migration novo |

## 9. Rollback procedure

**Se migration falhar:**
```sql
-- Migration 1 (extensions) — reverter colunas adicionadas:
ALTER TABLE public.god_tasks
  DROP COLUMN IF EXISTS due_date_ts,
  DROP COLUMN IF EXISTS start_date_ts,
  DROP COLUMN IF EXISTS time_estimate_ms,
  DROP COLUMN IF EXISTS time_spent_ms,
  DROP COLUMN IF EXISTS archived,
  DROP COLUMN IF EXISTS clickup_status_id,
  DROP COLUMN IF EXISTS clickup_status_label,
  DROP COLUMN IF EXISTS clickup_list_id,
  DROP COLUMN IF EXISTS clickup_folder_id,
  DROP COLUMN IF EXISTS clickup_parent_id,
  DROP COLUMN IF EXISTS last_event_id,
  DROP COLUMN IF EXISTS webhook_version;
-- (e equivalente para god_task_subtasks/checklist/comments/deps/tags)

-- Migration 2 (new tables) — reverter na ordem reversa de FK:
DROP TABLE IF EXISTS public.god_clickup_sync_state CASCADE;
DROP TABLE IF EXISTS public.god_clickup_webhooks CASCADE;
DROP TABLE IF EXISTS public.god_task_activity_log CASCADE;
DROP TABLE IF EXISTS public.god_task_time_entries CASCADE;
DROP TABLE IF EXISTS public.god_task_attachments CASCADE;
DROP TABLE IF EXISTS public.god_task_assignees CASCADE;
DROP TABLE IF EXISTS public.god_views CASCADE;
ALTER TABLE public.god_lists DROP COLUMN IF EXISTS folder_id;
DROP TABLE IF EXISTS public.god_folders CASCADE;

-- Migration 4 (backfill) — reverter:
TRUNCATE TABLE public.god_task_assignees;  -- antes do CASCADE acima
```

**Se bootstrap falhar a meio caminho:**
- Como é idempotente (RF-24), basta rodar `bootstrap-full` de novo. Nada precisa ser revertido.
- Para resetar progresso: `DELETE FROM god_clickup_sync_state WHERE scope='bootstrap';`
- Se quiser limpar dados parcialmente populados antes de re-bootstrap (decisão de Kaique): TRUNCATE nas tabelas espelho **na ordem reversa de FK**.

**Sinal de "rollback necessário":**
- Erro 429 do ClickUp em rajada (token bucket quebrado) → para bootstrap, ajusta bucket, re-roda
- Coluna nova em `god_tasks` causa erro 500 no app existente → DROP COLUMN imediato (queries antigas não usam as colunas novas, então é seguro)

## 10. Issues do gate PO v2 endereçados

- **I-13** (LOW) — Race bootstrap vs webhook IN: este épico **não registra webhook**; só E1 registra após bootstrap terminar (RF-28). Aplica-se também: deletar webhook ANTIGO do ClickUp via `clickup.delete_webhook(old_id)` **antes** do bootstrap (passo 1.5 do cutover SPEC §11.3 sugerido pelo gate). Vai como nota na story E0.S7.
- **I-13b** (LOW) — Colisão de nome `god_views`: comentário SQL no migration novo deixa explícito.
- **I-14** (LOW) — `god_views.config JSONB` sem schema: durante bootstrap dry-run, coletar 1 sample de cada `tipo` de view e anexar no commit como referência. Não bloqueia.
- **I-18** (LOW) — Backfill name-match frágil: AC-E0.3 cobre validação ≥95%.

## 11. Estimativa

| Cenário | Dias úteis |
|---------|------------|
| Low (sem surpresa, schema aplica limpo, bootstrap em <1h) | **3** |
| Likely (1 round de ajuste no bucket, dry-run estima mal por 30%, 1 ajuste de backfill) | **4** |
| High (Supabase timeout em ALTER, bootstrap quebra a meio e precisa retomar 2×, name-match cobre <90% e precisa rodada manual) | **5** |

Calibrado contra estimativa PO v2 risk-adjusted: 3-4d ✓.

## 12. Sequenciamento (paralelo possível dentro do épico)

```
E0.S1 ──┐
E0.S2 ──┼──> E0.S3 (RLS depende de tabelas existirem)
        │         │
        │         └──> E0.S4 (backfill depende de assignees existir)
        │
E0.S5 (ClickUpClient) ─────────┐
                               │
                               ├──> E0.S6 (apply_task_snapshot)
                               │           │
                               │           └──> E0.S7 (endpoint bootstrap-full)
                               │                       │
                               │                       └──> E0.S8 (CLI + dogfood)
```

**Paralelizável:** S1+S2+S5 podem rodar simultaneamente (DBA faz migrations enquanto dev escreve ClickUpClient). S3+S4 dependem de S2.

**Dec aberta D-6 (janela manutenção):** abrir antes de S8 (execução real). S1-S7 não dependem da decisão.

---

**Próximo passo:** `@sm *create-next-story` no E0.S1.
