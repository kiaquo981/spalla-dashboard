---
id: E0.S2
epic: EPIC-CLICKUP-MIRROR-E0-2026-05-26
titulo: "Migration 2: criar 8 tabelas novas (god_folders, god_task_assignees, god_task_attachments, god_task_time_entries, god_task_activity_log, god_clickup_webhooks, god_clickup_sync_state, god_views)"
iniciativa: "ClickUp → Spalla Mirror 100% (One-Way Passive)"
data: 2026-05-26
autor: River (aiox-sm)
status: Draft
responsavel_dev: TBD
qa_reviewer: TBD
prioridade: Critical
estimativa: "1 dia útil"
paralela_com: E0.S1
bloqueia:
  - E0.S3 (RLS depende das tabelas existirem)
  - E0.S4 (backfill assignees depende de god_task_assignees existir)
  - E0.S5
  - E0.S6
  - E0.S7
  - E0.S8
  - E1 (todos os épicos seguintes)
dependencias: nenhuma (paralela à E0.S1)
---

# E0.S2 — Migration 2: criar 8 tabelas novas

## Histórico de revisões

| Versão | Data | Autor | Resumo |
|--------|------|-------|--------|
| v1.0 | 2026-05-26 | River (aiox-sm) | Draft inicial. Verificações brownfield executadas. Lições da E0.S1 gate QA aplicadas preventivamente. |

---

## User Story

Como sistema Spalla, quero ter as 8 tabelas espelho ClickUp criadas no schema `public`, para que o ClickUpClient, o webhook handler, o bootstrap e o reconciler possam gravar dados de folders, assignees, anexos, time entries, activity log, webhooks, sync state e views sem falhar por tabela inexistente.

---

## Contexto e motivação

O schema atual do Spalla tem tabelas de tasks, lists e spaces, mas não tem entidades secundárias do ClickUp (quem está atribuído, quanto tempo foi logado, quais anexos existem, que views o workspace tem). Esta migration cria as 8 tabelas que cobrem esses dados, junto com a coluna `folder_id` na `god_lists` existente (que liga lists a folders no modelo hierárquico do ClickUp).

Esta story é **paralela à E0.S1** (que faz ALTER em tabelas existentes; esta cria tabelas novas — zero overlap de DDL). Pode ser pega por dev diferente ou pelo mesmo dev em sequência logo após S1. E0.S3 (RLS) bloqueia em ambas — só começa quando S1 e S2 terminarem.

Tabelas novas começam vazias. Sem lock significativo, sem rewrite, sem risco de timeout. Não é necessária janela de manutenção formal (CREATE TABLE em tabela vazia é O(1)).

---

## Acceptance Criteria

**AC1** — A migration `20260527010100_clickup_mirror_new_tables.sql` aplica em produção (Supabase Case `knusqfbvhsqworzyhvip`) sem erro, sem timeout.

**AC2** — As 8 tabelas existem após a migration, verificável via:
```sql
SELECT tablename FROM pg_tables
WHERE schemaname = 'public'
  AND tablename IN (
    'god_folders', 'god_task_assignees', 'god_task_attachments',
    'god_task_time_entries', 'god_task_activity_log',
    'god_clickup_webhooks', 'god_clickup_sync_state', 'god_views'
  )
ORDER BY tablename;
-- Esperado: 8 linhas.
```

**AC3** — Todas as colunas existem com tipos, defaults e NOT NULL corretos (verificável via `information_schema.columns` com `data_type`, `column_default`, `is_nullable` — ver §Requisitos de teste).

**AC4** — PKs corretas:
- `god_task_assignees` tem PK composta `(task_id, member_id, role)` — sem coluna `id` UUID.
- `god_clickup_sync_state` tem PK composta `(scope, scope_id)`.
- `god_task_activity_log` tem `id BIGSERIAL` (não UUID — volume alto, sequência inteira mais eficiente).
- Demais tabelas têm PK simples UUID ou VARCHAR(50).

Verificável via:
```sql
SELECT tc.table_name, kcu.column_name, tc.constraint_type
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON tc.constraint_name = kcu.constraint_name
WHERE tc.constraint_type = 'PRIMARY KEY'
  AND tc.table_schema = 'public'
  AND tc.table_name IN (
    'god_folders', 'god_task_assignees', 'god_task_attachments',
    'god_task_time_entries', 'god_task_activity_log',
    'god_clickup_webhooks', 'god_clickup_sync_state', 'god_views'
  )
ORDER BY tc.table_name, kcu.ordinal_position;
-- Conferir: god_task_assignees tem 3 colunas na PK; god_clickup_sync_state tem 2.
```

**AC5** — FKs resolvem: tentar INSERT com chave estrangeira inválida falha com `23503 foreign_key_violation`. Exemplo:
```sql
INSERT INTO public.god_task_assignees (task_id, member_id, role)
VALUES (gen_random_uuid(), 'membro-que-nao-existe', 'assignee');
-- Esperado: ERROR 23503 foreign_key_violation (referência a spalla_members(id))
```

**AC6** — CHECK constraints rejeitam valores inválidos com `23514 check_violation`. Usar CTE com todos os campos NOT NULL preenchidos para disparar especificamente o CHECK (não `23502 not_null_violation`):

```sql
-- Teste: god_task_assignees.role inválido
WITH t AS (
  SELECT id FROM public.god_tasks LIMIT 1
), m AS (
  SELECT id FROM public.spalla_members LIMIT 1
)
INSERT INTO public.god_task_assignees (task_id, member_id, role)
SELECT t.id, m.id, 'gerente' FROM t, m;
-- Esperado: ERROR 23514 check_violation (role_check)

-- Teste: god_task_attachments.download_status inválido
WITH t AS (SELECT id FROM public.god_tasks LIMIT 1)
INSERT INTO public.god_task_attachments (task_id, filename, download_status)
SELECT t.id, 'test.pdf', 'garbage' FROM t;
-- Esperado: ERROR 23514 check_violation (download_status_check)

-- Teste: god_views.parent_type inválido
INSERT INTO public.god_views (id, parent_type, parent_id, nome, tipo)
VALUES ('v-test', 'wrong', 'x', 'Test', 'list');
-- Esperado: ERROR 23514 check_violation (parent_type_check)

-- Teste: god_views.tipo inválido
INSERT INTO public.god_views (id, parent_type, parent_id, nome, tipo)
VALUES ('v-test2', 'space', 'x', 'Test', 'unknown');
-- Esperado: ERROR 23514 check_violation (tipo_check)

-- Teste: god_task_activity_log.source inválido
INSERT INTO public.god_task_activity_log (event_type, event_id, source, payload)
VALUES ('taskCreated', 'evt-001', 'hacked', '{}');
-- Esperado: ERROR 23514 check_violation (source_check)

-- Teste: god_clickup_webhooks.status inválido
INSERT INTO public.god_clickup_webhooks (clickup_webhook_id, team_id, endpoint_url, events, secret_hash, status)
VALUES ('wh-001', 'team-001', 'https://x.com', ARRAY['taskCreated'], 'hash', 'broken');
-- Esperado: ERROR 23514 check_violation (status_check)

-- Teste: god_clickup_sync_state.scope inválido
INSERT INTO public.god_clickup_sync_state (scope, scope_id, last_synced_at_ms)
VALUES ('wrong', 'global', 0);
-- Esperado: ERROR 23514 check_violation (scope_check)

-- Cleanup: remover qualquer dado inserido por testes que não falharam
```

**AC7** — UNIQUE constraints rejeitam duplicatas nos campos de IDs externos:
```sql
-- Exemplo: god_folders.clickup_folder_id duplicado
INSERT INTO public.god_folders (id, space_id, nome, clickup_folder_id)
SELECT 'f-test-1', id, 'Folder Teste', 'cu-folder-123' FROM public.god_spaces LIMIT 1;
-- 2ª inserção com mesmo clickup_folder_id:
INSERT INTO public.god_folders (id, space_id, nome, clickup_folder_id)
SELECT 'f-test-2', id, 'Folder Teste 2', 'cu-folder-123' FROM public.god_spaces LIMIT 1;
-- Esperado: ERROR 23505 unique_violation (god_folders_clickup_folder_id_key)
-- Cleanup: DELETE FROM public.god_folders WHERE id IN ('f-test-1','f-test-2');
```
Verificar analogamente para: `god_task_attachments.clickup_attachment_id`, `god_task_time_entries.clickup_entry_id`, `god_views.clickup_view_id`, `god_task_activity_log.event_id`, `god_clickup_webhooks.clickup_webhook_id`.

**AC8** — ALTER em `god_lists` adiciona `folder_id` referenciando `god_folders(id)` sem erro. Lists existentes ficam com `folder_id IS NULL` (semântica: "folderless list"):
```sql
SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'god_lists'
  AND column_name = 'folder_id';
-- Esperado: 1 linha, data_type='character varying', is_nullable='YES'
```

**AC9** — Os 10 índices criados pela migration existem:
```sql
SELECT indexname FROM pg_indexes
WHERE schemaname = 'public'
  AND indexname IN (
    'idx_god_folders_space_id',
    'idx_god_task_assignees_member',
    'idx_god_task_attachments_task_id',
    'idx_god_task_attachments_pending',
    'idx_god_task_time_entries_task',
    'idx_god_task_time_entries_member',
    'idx_god_views_parent',
    'idx_activity_log_task',
    'idx_activity_log_clickup_task',
    'idx_activity_log_received',
    'idx_activity_log_outcome'
  )
ORDER BY indexname;
-- Esperado: 11 linhas (god_task_activity_log tem 4 índices).
-- Nota: o prompt lista 10 índices mas o DDL cria 11 (4 em activity_log).
-- Conferir contagem real contra DDL do SPEC §2.2.
```

**AC10** — PostgREST schema cache recarregado (`NOTIFY pgrst, 'reload schema'`) — as 8 tabelas aparecem na API REST:
```bash
curl -s "https://knusqfbvhsqworzyhvip.supabase.co/rest/v1/god_folders?select=id&limit=1" \
  -H "apikey: <anon-key>" | jq .
# Esperado: [] (array vazio — tabela existe mas está vazia).
# Se vier {"code":"PGRST204",...} → reload não pegou → restart API manual via dashboard.
```

---

## Tasks / Subtasks

- [ ] **[PRE-CHECK 1]** Confirmar que nenhuma das 8 tabelas existe em dev:
  ```sql
  SELECT tablename FROM pg_tables
  WHERE schemaname = 'public'
    AND tablename IN (
      'god_folders', 'god_task_assignees', 'god_task_attachments',
      'god_task_time_entries', 'god_task_activity_log',
      'god_clickup_webhooks', 'god_clickup_sync_state', 'god_views'
    );
  -- Esperado: 0 linhas. Se vier alguma → PARAR e investigar antes de continuar.
  ```

- [ ] **[PRE-CHECK 2]** Confirmar que os parents de FK existem:
  ```sql
  SELECT tablename FROM pg_tables
  WHERE schemaname = 'public'
    AND tablename IN ('god_spaces', 'spalla_members', 'god_tasks', 'god_lists');
  -- Esperado: 4 linhas (todos existem — confirmado via 20260323100318_clickup_model.sql).
  ```

- [ ] **[PRE-CHECK 3]** Confirmar que `god_lists.folder_id` ainda NÃO existe (ALTER vai adicionar):
  ```sql
  SELECT column_name FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name = 'god_lists'
    AND column_name = 'folder_id';
  -- Esperado: 0 linhas. Se vier 1 linha → coluna já existe → a linha de ALTER será no-op (IF NOT EXISTS).
  ```

- [ ] **[PRE-CHECK 4]** Snapshot das tabelas antes da migration (guardar output para diff):
  ```sql
  SELECT tablename FROM pg_tables
  WHERE schemaname = 'public'
  ORDER BY tablename;
  ```

- [ ] Criar arquivo `supabase/migrations/20260527010100_clickup_mirror_new_tables.sql`

- [ ] Adicionar comentário de cabeçalho no topo do arquivo:
  ```sql
  -- Story E0.S2 — 8 tabelas novas do ClickUp Mirror (Migration 2/5)
  -- Iniciativa: ClickUp → Spalla Mirror 100% (One-Way Passive)
  -- Ref: docs/epics/EPIC-CLICKUP-MIRROR-E0-schema-bootstrap.md
  -- Ref: docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §2.2
  -- Autor: [dev] / [data]
  -- ROLLBACK: ver §Rollback neste arquivo e §9 do épico E0
  --
  -- AVISO I-13b: Esta migration cria a TABELA `god_views` (espelho de views do ClickUp).
  -- NÃO confundir com `sql/migrations/08-SQL-god-views-v2.sql` que cria PostgreSQL VIEWS
  -- auxiliares (`vw_god_overview`, `vw_god_timeline`, `vw_god_tarefas`, etc) —
  -- semânticas completamente distintas: uma é dado ClickUp, as outras são queries materializadas.
  ```

- [ ] Copiar DDL literal do SPEC §2.2 (seção "8 tabelas novas") — não reescrever, não adaptar. O DDL completo está em `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §2.2`. Inclui: 8 CREATE TABLE + 1 ALTER TABLE + 11 CREATE INDEX.

- [ ] Aplicar via `supabase db push` em ambiente dev primeiro

- [ ] Validar via AC2 (tabelas existem), AC3 (colunas/tipos), AC4 (PKs):
  ```sql
  -- AC2: 8 tabelas existem
  SELECT tablename FROM pg_tables
  WHERE schemaname = 'public'
    AND tablename IN (
      'god_folders', 'god_task_assignees', 'god_task_attachments',
      'god_task_time_entries', 'god_task_activity_log',
      'god_clickup_webhooks', 'god_clickup_sync_state', 'god_views'
    )
  ORDER BY tablename;
  -- Esperado: 8 linhas.

  -- AC3: exemplar de colunas críticas com tipos
  SELECT table_name, column_name, data_type, is_nullable, column_default
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name IN (
      'god_folders','god_task_assignees','god_task_attachments',
      'god_task_time_entries','god_task_activity_log',
      'god_clickup_webhooks','god_clickup_sync_state','god_views'
    )
    AND column_name IN (
      'id','task_id','member_id','role','download_status',
      'event_id','source','scope','scope_id','parent_type','tipo',
      'start_ms','billable','fail_count','last_synced_at_ms'
    )
  ORDER BY table_name, column_name;
  -- Conferir: id em god_folders = character varying; id em god_task_attachments = uuid;
  --           id em god_task_activity_log = bigint (BIGSERIAL); billable default = 'false';
  --           last_synced_at_ms default = '0'; fail_count default = '0'.
  ```

- [ ] Testar FK violations (AC5), CHECK violations (AC6), UNIQUE violations (AC7) — ver scripts em §Requisitos de teste

- [ ] Testar idempotência: rodar migration duas vezes em dev — não deve retornar erro

- [ ] Snapshot pós-migration + diff contra pré-check 4 (esperado: +8 tabelas novas, `god_lists` com nova coluna)

- [ ] Validar AC8 — `god_lists.folder_id` existe como nullable VARCHAR(50) referenciando `god_folders(id)`

- [ ] Smoke test do app em dev: `GET /api/clickup/command-center` continua respondendo com mesmo status (regressão zero)

- [ ] Aplicar em produção via `supabase db push --linked` ou via SQL Editor do Supabase Case `knusqfbvhsqworzyhvip` — **sem necessidade de janela formal** (tabelas novas vazias, lock trivial; `ALTER TABLE god_lists ADD COLUMN IF NOT EXISTS` é O(1) em PG11+)

- [ ] Recarregar schema cache do PostgREST:
  ```sql
  NOTIFY pgrst, 'reload schema';
  ```
  Ou via dashboard Supabase: Settings → API → Restart API

- [ ] Validar AC10 — tabelas aparecem na API REST via `curl` (ver script em §Requisitos de teste)

- [ ] PR cross-fork:
  ```bash
  git push origin feature/e0-s2-clickup-new-tables
  gh pr create --repo case-company/spalla-dashboard --base develop \
    --title "feat(E0.S2): migration 8 tabelas novas ClickUp mirror" \
    --body "Story E0.S2 — Migration 2/5 do épico ClickUp Mirror. Ver docs/stories/STORY-CLICKUP-MIRROR-E0.S2-migration-new-tables.md. Paralela à E0.S1 (zero overlap de DDL)."
  ```
  Nota: push para `origin` (kiaquo981) e PR apontando para `case-company/spalla-dashboard:develop`. PR cross-fork via `gh` — não via GitHub UI.

- [ ] Atualizar DoD do épico E0: marcar "Migration 2 aplicada ✓"

---

## DDL de referência (copiar literalmente do SPEC §2.2)

O dev deve copiar o bloco completo de `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`, seção **§2.2 — 8 tabelas novas**. O DDL completo está lá com comentários e é o source-of-truth (não reescrever — drift risk).

Resumo do que o DDL faz (não reescrever — só para referência rápida):

| Tabela | PK | Índices | FKs principais | CHECKs |
|--------|----|---------|---------------|--------|
| `god_folders` | `id VARCHAR(50)` | 1 (space_id) | `→ god_spaces(id)` | — |
| `god_task_assignees` | `(task_id, member_id, role)` | 1 (member_id) | `→ god_tasks(id)`, `→ spalla_members(id)` | `role IN ('assignee','watcher')` |
| `god_task_attachments` | `id UUID` | 2 (task_id + partial pending) | `→ god_tasks(id)`, `→ spalla_members(id)` | `download_status IN (...)` |
| `god_task_time_entries` | `id UUID` | 2 (task_id + member_id) | `→ god_tasks(id)`, `→ spalla_members(id)` | — |
| `god_views` | `id VARCHAR(50)` | 1 (parent_type, parent_id) | — | `parent_type IN (...)`, `tipo IN (15 valores)` |
| `god_task_activity_log` | `id BIGSERIAL` | 4 (task_id, clickup_task_id, received_at DESC, partial outcome='error') | `→ god_tasks(id)` | `source IN ('webhook','reconcile','bootstrap','manual')` |
| `god_clickup_webhooks` | `id UUID` | — | — | `status IN ('active','degraded','failing','retired')` |
| `god_clickup_sync_state` | `(scope, scope_id)` | — | — | `scope IN ('global','list','folder','space','bootstrap')` |

Mais: `ALTER TABLE god_lists ADD COLUMN IF NOT EXISTS folder_id VARCHAR(50) REFERENCES god_folders(id)`.

---

## Dev Notes — Contexto brownfield crítico

**Tabelas vazias = lock trivial:** CREATE TABLE não adquire lock em tabelas existentes. O ALTER em `god_lists` adiciona uma coluna nullable sem default — `ADD COLUMN IF NOT EXISTS` com FK nullable é O(1) no PG11+ (não reescreve linhas existentes). Janela de manutenção formal não é necessária para esta migration.

**`god_lists.folder_id` é nullable por design:** lists existentes ficam com `folder_id IS NULL`, que significa "folderless list" (lista diretamente sob um space, sem folder intermediário). Este é o estado correto para todos os lists existentes — o bootstrap E0.S7 vai preencher `folder_id` quando detectar a hierarquia folder do ClickUp via `GET /space/{id}/folder`. Não preencher agora = correto.

**`god_task_assignees` sem coluna `id`:** PK composta `(task_id, member_id, role)`. Para inserir: todos os 3 campos são obrigatórios. Para upsert: `ON CONFLICT (task_id, member_id, role) DO UPDATE SET ...`. O `apply_task_snapshot` (E0.S6) precisa saber disso.

**`god_task_activity_log.id BIGSERIAL` (não UUID):** log de alto volume (~centenas de eventos/dia), sequência inteira é mais eficiente que UUID (menor índice B-tree, mais compacto em disco, melhor cache hit). É uma exceção intencional ao padrão UUID das outras tabelas — não é erro.

**`god_clickup_sync_state` compound PK `(scope, scope_id)`:** permite múltiplos watermarks sem colisão:
- `('global', 'allin')` — cursor global do reconciler
- `('list', 'list-abc123')` — cursor de uma list específica
- `('bootstrap', 'allin')` — progresso do bootstrap E0.S7

**`god_views.tipo` tem 15 valores no CHECK:** cobre todas as view types que o ClickUp v2 suporta hoje. Se o ClickUp adicionar `pivot_table` no futuro, vai exigir nova migration com `ALTER TABLE god_views ADD CONSTRAINT ... CHECK (tipo IN (..., 'pivot_table'))` — ou simplesmente dropar e recriar o CHECK. Documentar como conhecida limitação (I-14 do gate PO).

**`god_views.config JSONB` sem schema validado (I-14):** a coluna armazena configuração de view (filtros, colunas visíveis, agrupamentos) que o ClickUp retorna por view. Schema varia por `tipo`. Durante o bootstrap dry-run (E0.S8), coletar 1 sample de cada `tipo` presente no workspace e anexar ao commit/PR como referência — não bloqueia esta story.

**PostgREST schema cache:** após a migration, as tabelas novas só aparecem na API REST após `NOTIFY pgrst, 'reload schema'` (sem isso, `god_task_assignees` não aparece no Supabase REST e E0.S5/S6/S7 não conseguem escrever via REST). Ver AC10.

**Pasta de migration:** usar `supabase/migrations/` (não `sql/migrations/` — arquivos em `sql/` são legado histórico, não são aplicados pelo Supabase CLI automaticamente).

**Comentário anti-confusão I-13b (obrigatório):** adicionar no cabeçalho da migration o comentário explicitando que esta cria a TABELA `god_views`, distinta das PostgreSQL VIEWS `vw_god_*` criadas em `sql/migrations/08-SQL-god-views-v2.sql`. O arquivo 08 cria: `vw_god_contexto_ia`, `vw_god_pendencias`, `vw_god_calls`, `vw_god_direcionamentos`, `vw_god_vendas`, `vw_god_tarefas`, `vw_god_timeline`, `vw_god_cohort`, `vw_god_overview` — todas PostgreSQL VIEWS, não tabelas. Semânticas completamente distintas.

---

## Requisitos de teste

**Smoke test pós-migration (dev e prod):**
- Dashboard principal abre sem erro 500
- `GET /api/clickup/command-center` responde com mesmo status do pré-migration (regressão zero)

**Teste de AC2 — 8 tabelas existem:**
```sql
SELECT tablename FROM pg_tables
WHERE schemaname = 'public'
  AND tablename IN (
    'god_folders', 'god_task_assignees', 'god_task_attachments',
    'god_task_time_entries', 'god_task_activity_log',
    'god_clickup_webhooks', 'god_clickup_sync_state', 'god_views'
  )
ORDER BY tablename;
-- Esperado: 8 linhas.
```

**Teste de AC3 — colunas com tipos e defaults:**
```sql
SELECT table_name, column_name, data_type, is_nullable, column_default
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name IN (
    'god_folders','god_task_assignees','god_task_attachments',
    'god_task_time_entries','god_task_activity_log',
    'god_clickup_webhooks','god_clickup_sync_state','god_views'
  )
ORDER BY table_name, column_name;
-- Conferir colunas críticas:
-- god_task_activity_log.id = bigint (BIGSERIAL)
-- god_task_attachments.download_status = text, column_default = '''pending'''
-- god_task_assignees.role = text, column_default = '''assignee'''
-- god_task_time_entries.billable = boolean, column_default = 'false'
-- god_clickup_sync_state.last_synced_at_ms = bigint, column_default = '0'
-- god_clickup_webhooks.fail_count = integer, column_default = '0'
-- god_views.ativo = boolean, column_default = 'true'
-- god_views.visivel_no_spalla = boolean, column_default = 'true'
```

**Teste de AC5 — FK violation:**
```sql
INSERT INTO public.god_task_assignees (task_id, member_id, role)
VALUES (gen_random_uuid(), 'membro-que-nao-existe', 'assignee');
-- Esperado: ERROR 23503 foreign_key_violation (referência spalla_members)
```

**Teste de AC6 — CHECK violations (CTE para evitar 23502):**
```sql
-- CHECK role em god_task_assignees
WITH t AS (SELECT id FROM public.god_tasks LIMIT 1),
     m AS (SELECT id FROM public.spalla_members LIMIT 1)
INSERT INTO public.god_task_assignees (task_id, member_id, role)
SELECT t.id, m.id, 'gerente' FROM t, m;
-- Esperado: ERROR 23514 god_task_assignees_role_check

-- CHECK download_status em god_task_attachments
WITH t AS (SELECT id FROM public.god_tasks LIMIT 1)
INSERT INTO public.god_task_attachments (task_id, filename, download_status)
SELECT t.id, 'test.pdf', 'garbage' FROM t;
-- Esperado: ERROR 23514 check_violation

-- CHECK parent_type em god_views
INSERT INTO public.god_views (id, parent_type, parent_id, nome, tipo)
VALUES ('vtest-1', 'wrong', 'x', 'Test', 'list');
-- Esperado: ERROR 23514 check_violation

-- CHECK tipo em god_views
INSERT INTO public.god_views (id, parent_type, parent_id, nome, tipo)
VALUES ('vtest-2', 'space', 'x', 'Test', 'unknown');
-- Esperado: ERROR 23514 check_violation

-- CHECK source em god_task_activity_log
INSERT INTO public.god_task_activity_log (event_type, event_id, source, payload)
VALUES ('taskCreated', 'evt-test-001', 'hacked', '{}');
-- Esperado: ERROR 23514 check_violation

-- CHECK status em god_clickup_webhooks
INSERT INTO public.god_clickup_webhooks
  (clickup_webhook_id, team_id, endpoint_url, events, secret_hash, status)
VALUES ('wh-test', 'team-test', 'https://x.com', ARRAY['taskCreated'], 'hash', 'broken');
-- Esperado: ERROR 23514 check_violation

-- CHECK scope em god_clickup_sync_state
INSERT INTO public.god_clickup_sync_state (scope, scope_id, last_synced_at_ms)
VALUES ('wrong', 'global', 0);
-- Esperado: ERROR 23514 check_violation
```

**Teste de AC7 — UNIQUE violation (exemplo god_folders):**
```sql
-- Inserção válida
INSERT INTO public.god_folders (id, space_id, nome, clickup_folder_id)
SELECT 'f-test-1', id, 'Folder Teste', 'cu-folder-123' FROM public.god_spaces LIMIT 1;
-- Segunda com mesmo clickup_folder_id:
INSERT INTO public.god_folders (id, space_id, nome, clickup_folder_id)
SELECT 'f-test-2', id, 'Folder Teste 2', 'cu-folder-123' FROM public.god_spaces LIMIT 1;
-- Esperado: ERROR 23505 unique_violation
-- Cleanup: DELETE FROM public.god_folders WHERE id IN ('f-test-1','f-test-2');
```

**Teste de AC9 — índices existem:**
```sql
SELECT COUNT(*) FROM pg_indexes
WHERE schemaname = 'public'
  AND indexname IN (
    'idx_god_folders_space_id',
    'idx_god_task_assignees_member',
    'idx_god_task_attachments_task_id',
    'idx_god_task_attachments_pending',
    'idx_god_task_time_entries_task',
    'idx_god_task_time_entries_member',
    'idx_god_views_parent',
    'idx_activity_log_task',
    'idx_activity_log_clickup_task',
    'idx_activity_log_received',
    'idx_activity_log_outcome'
  );
-- Esperado: 11 linhas.
```

**Teste de idempotência:**
```bash
supabase db push  # primeira vez
supabase db push  # segunda vez — não deve retornar erro
```

**Verificação pós-PostgREST reload (cobre AC10):**
```bash
curl -s "https://knusqfbvhsqworzyhvip.supabase.co/rest/v1/god_folders?select=id&limit=1" \
  -H "apikey: <anon-key>" | jq .
# Esperado: [] (array vazio — tabela existe mas está vazia).
# Se vier {"code":"PGRST204",...} → reload não pegou → restart API manual via dashboard.
```

---

## Riscos e mitigações

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| PostgREST cache stale após migration | Média | Alto (E0.S5/S6 não conseguem gravar) | `NOTIFY pgrst, 'reload schema'` obrigatório como etapa do DoD; validar via `curl` (AC10) |
| Dev confunde `god_views` tabela com `vw_god_*` views (I-13b) | Baixa | Baixo | Comentário SQL explícito no cabeçalho da migration |
| FK em `spalla_members` resolve para ID errado | Baixa | Baixo | Tabela `spalla_members` já tem 6 membros reais (Mariza/Heitor/Hugo/etc) inseridos em `20260323100318_clickup_model.sql:142` — parents existem |
| `god_views.tipo` CHECK fica desatualizado se ClickUp adicionar tipo novo | Baixa | Baixo (futuro) | I-14 reconhecido; nova migration `ALTER` resolve quando ocorrer — não bloqueia agora |
| Dev aplica em `sql/migrations/` ao invés de `supabase/migrations/` | Baixa | Alto | Dev note explícito; somente `supabase/migrations/` é aplicado pelo CLI |
| `god_lists.folder_id` FK falha se `god_folders` não existir ainda | Nenhuma | — | Ordem de DDL na migration: CREATE TABLE god_folders PRIMEIRO, ALTER TABLE god_lists DEPOIS — DDL do SPEC §2.2 já está na ordem correta |

---

## Rollback

Na ordem reversa de FK (tabelas que referenciam god_folders devem ser dropadas primeiro):

```sql
-- Reverter na ordem reversa de FK
DROP TABLE IF EXISTS public.god_clickup_sync_state CASCADE;
DROP TABLE IF EXISTS public.god_clickup_webhooks CASCADE;
DROP TABLE IF EXISTS public.god_task_activity_log CASCADE;
DROP TABLE IF EXISTS public.god_task_time_entries CASCADE;
DROP TABLE IF EXISTS public.god_task_attachments CASCADE;
DROP TABLE IF EXISTS public.god_task_assignees CASCADE;
DROP TABLE IF EXISTS public.god_views CASCADE;

-- Reverter ALTER em god_lists (dropar antes de dropar god_folders)
ALTER TABLE public.god_lists DROP COLUMN IF EXISTS folder_id;

-- Agora é seguro dropar god_folders (não há mais FKs apontando para ela)
DROP TABLE IF EXISTS public.god_folders CASCADE;

-- Recarregar PostgREST após rollback
NOTIFY pgrst, 'reload schema';
```

Todos os 11 índices são dropados automaticamente em cascata com as tabelas — nenhum DROP INDEX manual é necessário.

**Sinal de rollback necessário:** uma das tabelas novas causa erro 500 no app existente (improvável — o código existente não referencia essas tabelas). Se ocorrer, rollback é seguro e imediato.

---

## Dependências e sequenciamento

**Depende de:** nenhuma — é paralela à E0.S1. Pode iniciar sem esperar S1 terminar.

**Bloqueia diretamente:**
- E0.S3 (RLS nas tabelas novas) — espera S1 E S2 terminarem
- E0.S4 (backfill `responsavel TEXT → god_task_assignees`) — espera `god_task_assignees` existir
- E0.S6 (`apply_task_snapshot`) — usa `god_task_assignees` para gravar assignees
- E0.S7 (endpoint bootstrap) — popula todas as 8 tabelas
- E0.S8 (CLI) — execução real
- E1..E5 (todos esperam E0 completo)

**Paralelismo interno do épico:**
```
E0.S1 ──┐
E0.S2 ──┼──> E0.S3 ──> E0.S4
        │
E0.S5 ──┘──> E0.S6 ──> E0.S7 ──> E0.S8
```

---

## Definition of Done

- [ ] AC1 verificado — migration rodou sem erro em prod
- [ ] AC2 verificado — query `pg_tables` retorna 8 linhas
- [ ] AC3 verificado — colunas com `data_type` + `column_default` + `is_nullable` corretos conforme DDL do SPEC §2.2
- [ ] AC4 verificado — PKs compostas (`god_task_assignees` 3 colunas, `god_clickup_sync_state` 2 colunas) e `god_task_activity_log.id` como BIGSERIAL confirmados
- [ ] AC5 verificado — FK violation retorna `23503` (teste com `member_id` inexistente)
- [ ] AC6 verificado — 7 CHECK constraints testados via CTE com NOT NULL preenchidos, todos retornam `23514` (não `23502`)
- [ ] AC7 verificado — UNIQUE constraint em `god_folders.clickup_folder_id` rejeita duplicata com `23505`
- [ ] AC8 verificado — `god_lists.folder_id VARCHAR(50) NULLABLE` existe e referencia `god_folders(id)`
- [ ] AC9 verificado — 11 índices existem em `pg_indexes`
- [ ] AC10 verificado — `curl` para `god_folders` via API REST retorna `[]` (não PGRST204)
- [ ] Idempotência verificada — migration rodada 2× sem erro
- [ ] Comentário anti-confusão I-13b presente no cabeçalho da migration (god_views tabela ≠ vw_god_* views)
- [ ] Migration commitada em branch `feature/e0-s2-clickup-new-tables` com PR cross-fork: `kiaquo981/spalla-dashboard → case-company/spalla-dashboard:develop`
- [ ] Smoke test passou em prod: `GET /api/clickup/command-center` responde com mesmo status do pré-migration
- [ ] DoD do épico E0 atualizado: "Migration 2 aplicada ✓"

---

## Estimativa

**1 dia útil** (mais que S1 porque são 8 CREATEs + 1 ALTER + mais testes de FK/CHECK/UNIQUE/PK composta).

Cenário low: ½ dia (schema aplica limpo, testes passam de primeira, cache recarrega OK).
Cenário high: 1 dia (cache exige restart manual coordenado com Mariza, algum CHECK test precisa ajuste de dados dummy).
