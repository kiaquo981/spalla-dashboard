---
id: E0.S1
epic: EPIC-CLICKUP-MIRROR-E0-2026-05-26
titulo: "Migration 1: extensões aditivas em god_tasks/comments/subtasks/checklist/tags/deps"
iniciativa: "ClickUp → Spalla Mirror 100% (One-Way Passive)"
data: 2026-05-27
autor: River (aiox-sm)
status: Ready
responsavel_dev: Heitor (TBD confirmar)
qa_reviewer: TBD
prioridade: Critical
estimativa: "½–1 dia útil"
bloqueia:
  - E0.S2
  - E0.S3
  - E0.S4
  - E0.S5
  - E0.S6
  - E0.S7
  - E0.S8
  - E1 (todos os épicos seguintes)
dependencias: nenhuma
---

# E0.S1 — Migration 1: extensões aditivas em god_tasks/comments/subtasks/checklist/tags/deps

## Histórico de revisões

| Versão | Data | Autor | Resumo |
|--------|------|-------|--------|
| v1.0 | 2026-05-26 | River (aiox-sm) | Draft inicial após gate SM. |
| v1.1 | 2026-05-26 | River (aiox-sm) | Correções pós gate QA (CONCERNS): Q-1 conflito schema subtasks, Q-2 coexistência dep_type/tipo, Q-3 typo `autor`→`author`, Q-4 teste CHECK constraint corrigido. MEDs Q-5..Q-11 absorvidos. Status → Ready. |

QA Review v1: CONCERNS (4 HIGH endereçados em v1.1) — gate QA `QA-GATE-CLICKUP-MIRROR-E0.S1-2026-05-26.md`.

---

## User Story

Como sistema Spalla, quero ter as colunas ClickUp adicionadas nas tabelas `god_tasks`, `god_task_subtasks`, `god_task_checklist`, `god_task_comments`, `god_task_dependencies` e `god_task_tags`, para que o ClickUpClient, o webhook handler e o bootstrap possam gravar dados sem falhar por coluna inexistente.

---

## Contexto e motivação

O schema atual do Spalla espelha apenas campos básicos do ClickUp (status, prioridade, descrição). Para suportar o espelho 100% da iniciativa ClickUp Mirror, precisamos estender 6 tabelas já existentes com colunas que rastreiam IDs do ClickUp, datas, tempo, flags de ciclo de vida e dados de comentários enriquecidos.

Esta é a **migration mais crítica do épico E0** — sem ela, nenhum código de bootstrap, webhook ou reconciler consegue salvar dados. É um desbloqueador absoluto: S2..S8 e todos os épicos E1..E5 dependem dessas colunas existirem.

Todas as alterações são aditivas (`ADD COLUMN IF NOT EXISTS`), sem reescrita de linhas existentes no Postgres >= 11 para defaults constantes. Risco baixo em produção.

**Tabelas confirmadas como existentes** (verificado em `sql/migrations/07-SQL-god-tasks-schema.sql` e `sql/migrations/31-SQL-tags-schema.sql`).

---

## Acceptance Criteria

**AC1** — A migration `20260527010000_clickup_mirror_extensions.sql` aplica em produção (Supabase Case `knusqfbvhsqworzyhvip`) sem erro, sem timeout.

**AC2** — Após a migration, as seguintes colunas existem em cada tabela com os tipos corretos (verificável via `information_schema.columns` — ver query com `data_type` e `column_default` em §Requisitos de teste):
- `god_tasks` (12 novas): `due_date_ts BIGINT`, `start_date_ts BIGINT`, `time_estimate_ms BIGINT`, `time_spent_ms BIGINT`, `archived BOOLEAN DEFAULT false`, `clickup_status_id VARCHAR(50)`, `clickup_status_label VARCHAR(50)`, `clickup_list_id VARCHAR(50)`, `clickup_folder_id VARCHAR(50)`, `clickup_parent_id VARCHAR(50)`, `last_event_id VARCHAR(150)`, `webhook_version INT DEFAULT 0`
- `god_task_subtasks` (2 novas + 1 pré-existente ajustada): `clickup_id text` (coluna **pré-existente** desde `20260323210000`; tipo `text` mantido — ver Dev Note Q-1), `clickup_synced_at TIMESTAMPTZ`, `clickup_status TEXT`
- `god_task_checklist` (3 novas): `clickup_id VARCHAR(50)`, `clickup_checklist_group_id VARCHAR(50)`, `assignee_id VARCHAR(50)`
- `god_task_comments` (8 novas): `clickup_comment_id VARCHAR(50)`, `parent_comment_id VARCHAR(50)`, `resolved BOOLEAN DEFAULT false`, `reactions JSONB DEFAULT '[]'::JSONB`, `assignee TEXT`, `mentions TEXT[]`, `edited_at TIMESTAMPTZ`, `raw JSONB`
- `god_task_dependencies` (2 novas): `clickup_dep_id VARCHAR(50)`, `dep_type TEXT CHECK (dep_type IN ('blocking','waiting_on'))` — coexiste com `tipo` legacy Gantt (ver Dev Note Q-2)
- `god_task_tags` (2 novas): `clickup_tag_name VARCHAR(100)`, `cor VARCHAR(20)`

**AC3** — Os seguintes índices existem após a migration:
- `idx_god_tasks_clickup_list_id` em `god_tasks(clickup_list_id)`
- `idx_god_tasks_clickup_folder_id` em `god_tasks(clickup_folder_id)`
- `idx_god_tasks_archived` parcial em `god_tasks(archived) WHERE archived = false`
- `idx_god_task_subtasks_clickup_id` UNIQUE parcial em `god_task_subtasks(clickup_id) WHERE clickup_id IS NOT NULL`
- `idx_god_task_checklist_clickup_id` UNIQUE parcial em `god_task_checklist(clickup_id) WHERE clickup_id IS NOT NULL`
- `idx_god_task_comments_clickup_id` UNIQUE parcial em `god_task_comments(clickup_comment_id) WHERE clickup_comment_id IS NOT NULL`
- `idx_god_task_comments_task_id` em `god_task_comments(task_id)`

**AC4** — Idempotência verificada: rodar a migration duas vezes seguidas produz o mesmo estado final sem erro (graças ao `IF NOT EXISTS` em todos os `ADD COLUMN` e `CREATE INDEX`).

**AC5** — Defaults aplicados corretamente nas colunas que os definem:
- `god_tasks.archived` → `false`
- `god_tasks.webhook_version` → `0`
- `god_task_comments.resolved` → `false`
- `god_task_comments.reactions` → `'[]'::JSONB`

**AC6** — O CHECK constraint em `god_task_dependencies.dep_type` rejeita valores fora de `('blocking', 'waiting_on')`: um `INSERT` com `dep_type = 'invalid'` e todos os campos NOT NULL válidos (`task_id`, `depends_on`, `tipo`) falha **especificamente** com erro `23514 check_violation`, mensagem contendo `dep_type_check` (não erro `23502 not_null_violation` — ver Dev Note Q-4 e script de teste corrigido em §Requisitos de teste).

**AC7** — O schema cache do PostgREST/Supabase é recarregado após a migration (via `NOTIFY pgrst, 'reload schema';` ou restart da API), de forma que as colunas novas aparecem na API REST imediatamente.

**AC8** — Rollback testado em ambiente dev: os `DROP COLUMN IF EXISTS` correspondentes (conforme `docs/epics/EPIC-CLICKUP-MIRROR-E0-schema-bootstrap.md` §9) revertem sem erro.

**AC9** — Coexistência de colunas de dependência validada: `INSERT INTO god_task_dependencies` com `dep_type` setado para um valor ClickUp válido (`'blocking'` ou `'waiting_on'`) e `tipo` no default (`'finish_to_start'`) funciona. `dep_type` pode ser NULL (coluna nullable); `tipo` é NOT NULL com DEFAULT `'finish_to_start'` (legado — não pode ser NULL). As duas colunas são independentes por design (ver Dev Note Q-2).

---

## Tasks / Subtasks

- [ ] **[PRE-FLIGHT Q-1]** Antes de criar a migration, rodar os seguintes pré-checks no Supabase dev:
  ```sql
  -- 1a. Verificar pré-existência de colunas (esperado: apenas 1 linha — god_task_subtasks.clickup_id)
  SELECT table_name, column_name, data_type
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name IN ('god_tasks','god_task_subtasks','god_task_checklist',
                       'god_task_comments','god_task_dependencies','god_task_tags')
    AND column_name IN (
      'due_date_ts','start_date_ts','time_estimate_ms','time_spent_ms','archived',
      'clickup_status_id','clickup_status_label','clickup_list_id','clickup_folder_id',
      'clickup_parent_id','last_event_id','webhook_version',
      'clickup_id','clickup_synced_at','clickup_status',
      'clickup_checklist_group_id','assignee_id',
      'clickup_comment_id','parent_comment_id','resolved','reactions','assignee',
      'mentions','edited_at','raw',
      'clickup_dep_id','dep_type','clickup_tag_name','cor'
    );
  -- Se vier mais de 1 linha → PARAR e investigar antes de continuar.

  -- 1b. Verificar duplicatas em god_task_subtasks.clickup_id (esperado: 0 linhas)
  SELECT clickup_id, COUNT(*) FROM public.god_task_subtasks
  WHERE clickup_id IS NOT NULL
  GROUP BY 1 HAVING COUNT(*) > 1;
  -- Se vier alguma linha → PARAR e investigar (o índice UNIQUE vai falhar na criação).

  -- 1c. Capturar snapshot de índices ANTES da migration (guardar output pra diff)
  SELECT indexname, indexdef FROM pg_indexes
  WHERE schemaname = 'public'
    AND tablename IN ('god_tasks','god_task_subtasks','god_task_checklist',
                      'god_task_comments','god_task_dependencies','god_task_tags')
  ORDER BY tablename, indexname;

  -- 1d. Verificar tamanho das tabelas (threshold: >200k linhas → agendar janela)
  SELECT relname, reltuples::BIGINT AS rows_approx
  FROM pg_class WHERE relname IN
    ('god_tasks','god_task_subtasks','god_task_checklist',
     'god_task_comments','god_task_dependencies','god_task_tags');
  ```

- [ ] Criar arquivo `supabase/migrations/20260527010000_clickup_mirror_extensions.sql`
- [ ] Adicionar comentário de cabeçalho no topo do arquivo:
  ```sql
  -- Story E0.S1 — Extensões aditivas do ClickUp Mirror (Migration 1/5)
  -- Iniciativa: ClickUp → Spalla Mirror 100% (One-Way Passive)
  -- Ref: docs/epics/EPIC-CLICKUP-MIRROR-E0-schema-bootstrap.md
  -- Ref: docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §2.1
  -- Autor: Heitor / [data]
  -- ROLLBACK: ver §9 do épico E0
  -- NOTA Q-1: god_task_subtasks.clickup_id já existe como TEXT; migration dropa
  --           o índice não-UNIQUE existente (idx_subtasks_clickup_id) e recria UNIQUE.
  --           ADD COLUMN IF NOT EXISTS para clickup_id será no-op silencioso (esperado).
  ```
- [ ] Copiar o DDL completo do SPEC §2.1 literalmente (seção "Extensões em tabelas existentes") — não reescrever, não adaptar
- [ ] **[Q-1]** Na seção de `god_task_subtasks` da migration, adicionar ANTES do `CREATE UNIQUE INDEX`:
  ```sql
  -- Q-1: idx_subtasks_clickup_id existe como não-UNIQUE desde 20260323210000.
  -- Dropar o antigo e recriar como UNIQUE parcial (clickup_id mantém tipo text existente).
  DROP INDEX IF EXISTS public.idx_subtasks_clickup_id;
  CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_subtasks_clickup_id
    ON public.god_task_subtasks (clickup_id)
    WHERE clickup_id IS NOT NULL;
  ```
- [ ] Aplicar via `supabase db push` em ambiente dev/staging primeiro
- [ ] Validar no SQL Editor do Supabase (dev) que as colunas existem com tipos corretos:
  ```sql
  SELECT column_name, data_type, column_default
  FROM information_schema.columns
  WHERE table_schema = 'public'
    AND table_name IN ('god_tasks','god_task_subtasks','god_task_checklist',
                       'god_task_comments','god_task_dependencies','god_task_tags')
    AND column_name IN ('due_date_ts','webhook_version','clickup_id',
                        'clickup_comment_id','dep_type','clickup_tag_name')
  ORDER BY table_name, column_name;
  ```
- [ ] **[Q-6]** Validar diff de índices: rodar novamente a query de `pg_indexes` do pré-flight (1c) e comparar — o diff deve mostrar **exatamente +7 índices novos** e nunca duplicatas:
  - `idx_god_tasks_clickup_list_id`
  - `idx_god_tasks_clickup_folder_id`
  - `idx_god_tasks_archived`
  - `idx_god_task_subtasks_clickup_id` (substituiu `idx_subtasks_clickup_id`)
  - `idx_god_task_checklist_clickup_id`
  - `idx_god_task_comments_clickup_id`
  - `idx_god_task_comments_task_id`
- [ ] Testar idempotência: rodar a migration uma segunda vez no dev — não deve retornar erro
- [ ] **[Q-4]** Testar o CHECK constraint em `god_task_dependencies.dep_type` com valores NOT NULL válidos:
  ```sql
  -- Criar 2 tasks dummy pra referenciar
  WITH t AS (
    INSERT INTO public.god_tasks (titulo, status)
    VALUES ('qa-dummy-a', 'pendente'), ('qa-dummy-b', 'pendente')
    RETURNING id
  ), pair AS (SELECT array_agg(id) AS ids FROM t)
  INSERT INTO public.god_task_dependencies (task_id, depends_on, tipo, dep_type)
  SELECT ids[1], ids[2], 'finish_to_start', 'invalid' FROM pair;
  -- Esperado: ERROR 23514 check_violation especificamente no dep_type (não 23502 not_null_violation)
  -- Cleanup após o teste:
  -- DELETE FROM public.god_tasks WHERE titulo LIKE 'qa-dummy-%';
  ```
- [ ] Testar o default de `reactions` em `god_task_comments` (coluna `author`, não `autor`):
  ```sql
  INSERT INTO public.god_task_comments (task_id, author, texto)
  VALUES ('<uuid-valido>', 'test', 'test');
  SELECT reactions FROM public.god_task_comments WHERE author = 'test';
  -- Esperado: []
  -- Cleanup: DELETE FROM public.god_task_comments WHERE author = 'test';
  ```
- [ ] Fazer smoke test do app após migration em dev: abrir dashboard e verificar que não há erro 500
- [ ] Verificar que `GET /api/clickup/command-center` responde com status idêntico ao pré-migration (esperado: 200 ou mesmo código que antes — smoke test de regressão)
- [ ] Combinar janela de manutenção com Mariza para aplicação em produção (recomendação: fim de expediente ou fim de semana). **Threshold**: se `reltuples > 200000` em qualquer tabela (pré-flight 1d) → janela obrigatória com Mariza; ≤200k → pode aplicar fora do pico sem janela formal.
- [ ] Aplicar em produção (`supabase db push --linked` ou via SQL Editor do Supabase Case `knusqfbvhsqworzyhvip`)
- [ ] Recarregar schema cache do PostgREST:
  ```sql
  NOTIFY pgrst, 'reload schema';
  ```
  Ou via dashboard Supabase: Settings → API → Restart API
- [ ] Validar PostgREST pós-reload (AC7):
  ```bash
  curl -s "https://knusqfbvhsqworzyhvip.supabase.co/rest/v1/god_tasks?select=id,due_date_ts,webhook_version&limit=1" \
    -H "apikey: <anon-key>" | jq .
  # Esperado: JSON com chaves due_date_ts e webhook_version (mesmo que null).
  # Se vier PGRST204 "column not found" → reload não pegou → restart API manual.
  ```
- [ ] **[Q-5]** Abrir PR cross-fork:
  ```bash
  git push origin feature/e0-s1-clickup-extensions
  gh pr create --repo case-company/spalla-dashboard --base develop \
    --title "feat(E0.S1): migration extensões aditivas ClickUp mirror" \
    --body "Story E0.S1 — Migration 1/5 do épico ClickUp Mirror. Ver docs/stories/STORY-CLICKUP-MIRROR-E0.S1-migration-extensions.md"
  ```
  Nota: push pra `origin` (kiaquo981) e PR apontando pra `case-company/spalla-dashboard:develop`. PR cross-fork direto via `gh` — não via GitHub UI pra evitar fork errado.
- [ ] Documentar resultado no DoD do épico E0 (marcar "Migration 1 aplicada" ✓)

---

## DDL de referência (copiar literalmente do SPEC §2.1)

O dev deve copiar o bloco completo de `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`, seção **§2.1 Extensões em tabelas existentes**. O DDL completo está lá com comentários.

Resumo do que o DDL faz (não reescrever — só para referência):
- `god_tasks`: 12 colunas + 3 índices (2 simples + 1 parcial)
- `god_task_subtasks`: 3 colunas + 1 índice UNIQUE parcial
- `god_task_checklist`: 3 colunas + 1 índice UNIQUE parcial
- `god_task_comments`: 8 colunas + 2 índices (1 UNIQUE parcial + 1 simples em `task_id`)
- `god_task_dependencies`: 2 colunas (1 com CHECK constraint)
- `god_task_tags`: 2 colunas (sem índice adicional)

---

## Dev Notes — Contexto brownfield crítico

**Postgres >= 11 e defaults constantes:** `ADD COLUMN IF NOT EXISTS col BOOLEAN DEFAULT false` não reescreve linhas existentes — o Postgres armazena o default como metadado e serve o valor sem tocar no storage das rows. Seguro em produção mesmo com muitas linhas em `god_tasks`.

**VARCHAR(50) por consistência:** o schema existente usa `VARCHAR(50)` para IDs externos (exemplo: `god_spaces.clickup_space_id VARCHAR(50)`). Mantenha o padrão.

**`reactions JSONB DEFAULT '[]'::JSONB`:** use o cast explícito `'[]'::JSONB` — sem o cast, algumas versões do Postgres inferem o tipo como `text` no momento do default, o que causa inconsistência na coluna.

**PostgREST schema cache:** o backend Spalla usa Supabase REST API via `supabase_request()` em `14-APP-server.py`. O PostgREST faz cache do schema na inicialização. Após a migration, se o cache não for recarregado, chamadas que tentam gravar nas colunas novas podem retornar `column "due_date_ts" of relation "god_tasks" does not exist`. O `NOTIFY pgrst, 'reload schema';` resolve sem precisar reiniciar o servidor.

**Índices parciais:** `WHERE archived = false` e `WHERE clickup_id IS NOT NULL` economizam espaço e são mais rápidos para as queries esperadas (filtrar tasks ativas, buscar por clickup_id). Não têm impacto negativo em queries que não usam os filtros — o Postgres simplesmente ignora o índice nesse caso.

**[Dev Note Q-1] `god_task_subtasks.clickup_id` pré-existente — decisão de tipo e índice:**

A coluna `clickup_id` já existe em `god_task_subtasks` com tipo `text` desde a migration `20260323210000_subtasks_checklist_dependencies.sql` (linha 20). O `ADD COLUMN IF NOT EXISTS clickup_id VARCHAR(50)` do SPEC §2.1 será no-op silencioso — correto por design (`IF NOT EXISTS` não altera tipo).

**Decisão tomada [AUTO-DECISION]: aceitar tipo `text` existente (opção A — brownfield conservador).** Justificativa: `text` e `VARCHAR(50)` são equivalentes operacionais no Postgres para IDs ClickUp (nunca excedem 50 chars). Alterar o tipo exigiria `ALTER COLUMN ... TYPE` com possível lock de tabela. Custo de aceitar divergência cosmética com SPEC §2.1: zero em runtime. Divergência documentada aqui; SPEC pode ser atualizado retroativamente sem bloquear o dev.

O índice antigo `idx_subtasks_clickup_id` (não-UNIQUE) deve ser dropado antes de criar o `idx_god_task_subtasks_clickup_id` (UNIQUE parcial). Sem o DROP prévio, coexistirão dois índices com predicato idêntico — ambos funcionam, mas é desperdício. Pré-check obrigatório: verificar duplicatas em `clickup_id` antes do CREATE UNIQUE (ver task pré-flight).

**[Dev Note Q-2] Coexistência de `dep_type` (ClickUp) e `tipo` (Gantt) em `god_task_dependencies`:**

A tabela `god_task_dependencies` já tem a coluna `tipo TEXT NOT NULL DEFAULT 'finish_to_start'` com CHECK Gantt (`finish_to_start`, `start_to_start`, `finish_to_finish`, `start_to_finish`) desde a migration `20260323210000`. Esta story adiciona `dep_type TEXT CHECK (dep_type IN ('blocking','waiting_on'))` com semântica ClickUp.

**Decisão tomada [AUTO-DECISION]: coexistência intencional — NÃO unificar.** Justificativa: as duas colunas têm semânticas distintas e ciclos de vida independentes:
- `tipo` = dependência Gantt local no Spalla (criada pelo usuário via UI, ex: "esta task começa depois que aquela termina"). Campo NOT NULL com default.
- `dep_type` = espelho ClickUp (`blocking` / `waiting_on` conforme API ClickUp). Campo nullable — só populado em dependências originárias do ClickUp via `apply_task_snapshot`.

Dependências criadas localmente no Spalla: `tipo` preenchido com valor Gantt real, `dep_type = NULL`.
Dependências espelhadas do ClickUp: `dep_type` preenchido com `'blocking'` ou `'waiting_on'`; `tipo` recebe o DEFAULT `'finish_to_start'` automaticamente (coluna é NOT NULL com default — não pode ficar NULL; o default é semanticamente neutro nesse contexto de espelho ClickUp).
**Não unificar em uma coluna única** — a semântica Gantt e a semântica ClickUp são ortogonais. Qualquer tentativa de mapear `blocking` → `finish_to_start` seria uma aproximação falsa.

**[Dev Note Q-4] Teste de CHECK constraint em `dep_type` — NOT NULL mascara o erro:**

O teste óbvio `INSERT INTO god_task_dependencies (dep_type) VALUES ('invalid')` NÃO testa o CHECK constraint em `dep_type` — ele falha antes com `23502 not_null_violation` em `task_id` e `depends_on` (ambos NOT NULL na tabela). O AC6 fica "verde" pelo motivo errado.

O teste correto (ver §Requisitos de teste) usa um WITH CTE para criar 2 tasks dummy válidas e fazer o INSERT com todos os campos NOT NULL preenchidos, violando SOMENTE o CHECK em `dep_type`. Esperado: `ERROR 23514 check_violation`.

**Janela de manutenção — threshold concreto [Q-7]:** rodar pré-flight task 1d. Se `reltuples > 200000` em qualquer tabela → janela formal com Mariza é obrigatória antes de aplicar em prod. Se todas as tabelas forem ≤200k → pode aplicar fora do pico sem janela (ADD COLUMN é O(1) no PG11+; os índices novos são O(n) e podem levar alguns segundos, mas não bloqueiam reads).

**Arquivo de migration:** usar a pasta `supabase/migrations/` (não `sql/migrations/` — os arquivos em `sql/` são legado histórico, não são aplicados automaticamente pelo Supabase CLI). O padrão é `YYYYMMDDHHMMSS_descricao.sql`, o próximo disponível é `20260527010000_clickup_mirror_extensions.sql`.

---

## Rollback

Se a migration causar problema após aplicar em produção:

```sql
-- Reverter god_tasks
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

-- Reverter god_task_subtasks
ALTER TABLE public.god_task_subtasks
  DROP COLUMN IF EXISTS clickup_id,
  DROP COLUMN IF EXISTS clickup_synced_at,
  DROP COLUMN IF EXISTS clickup_status;

-- Reverter god_task_checklist
ALTER TABLE public.god_task_checklist
  DROP COLUMN IF EXISTS clickup_id,
  DROP COLUMN IF EXISTS clickup_checklist_group_id,
  DROP COLUMN IF EXISTS assignee_id;

-- Reverter god_task_comments
ALTER TABLE public.god_task_comments
  DROP COLUMN IF EXISTS clickup_comment_id,
  DROP COLUMN IF EXISTS parent_comment_id,
  DROP COLUMN IF EXISTS resolved,
  DROP COLUMN IF EXISTS reactions,
  DROP COLUMN IF EXISTS assignee,
  DROP COLUMN IF EXISTS mentions,
  DROP COLUMN IF EXISTS edited_at,
  DROP COLUMN IF EXISTS raw;

-- Reverter god_task_dependencies
ALTER TABLE public.god_task_dependencies
  DROP COLUMN IF EXISTS clickup_dep_id,
  DROP COLUMN IF EXISTS dep_type;

-- Reverter god_task_tags
ALTER TABLE public.god_task_tags
  DROP COLUMN IF EXISTS clickup_tag_name,
  DROP COLUMN IF EXISTS cor;
```

Os índices criados por esta migration são dropados automaticamente em cascata quando as colunas são removidas pelo rollback — **nenhum DROP INDEX manual é necessário**. Exceção: `idx_god_task_subtasks_clickup_id` (UNIQUE, criado pela migration em substituição ao `idx_subtasks_clickup_id` original). O rollback de `clickup_id` subtasks requer atenção especial: ao dropar a coluna `clickup_synced_at` e `clickup_status`, o índice UNIQUE `idx_god_task_subtasks_clickup_id` cai em cascata junto. Porém, o `idx_subtasks_clickup_id` original (não-UNIQUE) NÃO é recriado pelo rollback — se quiser restaurar exatamente o estado anterior, adicionar manualmente:
```sql
CREATE INDEX IF NOT EXISTS idx_subtasks_clickup_id
  ON public.god_task_subtasks(clickup_id) WHERE clickup_id IS NOT NULL;
```

Os DROPs são seguros — o app existente não usa essas colunas (foram adicionadas por esta migration).

**Sinal de rollback necessário:** coluna nova em `god_tasks` causa erro 500 no app existente (improvável — queries antigas não referenciam as colunas novas, mas se acontecer, DROP COLUMN é seguro e imediato).

---

## Requisitos de teste

**Smoke test pós-migration (dev e prod):**
- [ ] Dashboard principal abre sem erro 500
- [ ] Endpoint `GET /api/clickup/command-center` responde 200 (ou status idêntico ao pré-migration — smoke de regressão, não de funcionalidade nova)

**Teste de schema com tipos e defaults (cobre AC2 + Q-8):**
```sql
-- Verificar colunas novas em god_tasks com tipos e defaults
SELECT column_name, data_type, character_maximum_length, column_default
FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'god_tasks'
  AND column_name IN (
    'due_date_ts','start_date_ts','time_estimate_ms','time_spent_ms',
    'archived','clickup_status_id','clickup_status_label','clickup_list_id',
    'clickup_folder_id','clickup_parent_id','last_event_id','webhook_version'
  )
ORDER BY column_name;
-- Esperado: 12 linhas.
-- Conferir: due_date_ts/start_date_ts/time_estimate_ms/time_spent_ms = bigint
--           archived = boolean, column_default = 'false'
--           webhook_version = integer, column_default = '0'
--           clickup_status_id/label/list_id/folder_id/parent_id = character varying, length=50
--           last_event_id = character varying, length=150

SELECT COUNT(*) FROM information_schema.columns
WHERE table_schema = 'public'
  AND table_name = 'god_tasks'
  AND column_name IN (
    'due_date_ts','start_date_ts','time_estimate_ms','time_spent_ms',
    'archived','clickup_status_id','clickup_status_label','clickup_list_id',
    'clickup_folder_id','clickup_parent_id','last_event_id','webhook_version'
  );
-- Esperado: 12
```

**Teste de idempotência:**
```bash
supabase db push  # primeira vez
supabase db push  # segunda vez — não deve retornar erro
```

**Teste de CHECK constraint (corrigido — cobre AC6 + Q-4):**
```sql
-- CORRETO: fornecer task_id + depends_on válidos pra violar SÓ o CHECK em dep_type
WITH t AS (
  INSERT INTO public.god_tasks (titulo, status)
  VALUES ('qa-dummy-a', 'pendente'), ('qa-dummy-b', 'pendente')
  RETURNING id
), pair AS (SELECT array_agg(id) AS ids FROM t)
INSERT INTO public.god_task_dependencies (task_id, depends_on, tipo, dep_type)
SELECT ids[1], ids[2], 'finish_to_start', 'invalid' FROM pair;
-- Esperado: ERROR 23514 check_violation (mensagem deve conter referência ao dep_type)
-- NÃO deve ser 23502 not_null_violation.

-- Cleanup:
-- DELETE FROM public.god_tasks WHERE titulo LIKE 'qa-dummy-%';

-- Testar valor válido (deve funcionar):
WITH t AS (
  INSERT INTO public.god_tasks (titulo, status)
  VALUES ('qa-dummy-c', 'pendente'), ('qa-dummy-d', 'pendente')
  RETURNING id
), pair AS (SELECT array_agg(id) AS ids FROM t)
INSERT INTO public.god_task_dependencies (task_id, depends_on, tipo, dep_type)
SELECT ids[1], ids[2], 'finish_to_start', 'blocking' FROM pair;
-- Esperado: INSERT 0 1 (sucesso)
-- Cleanup: DELETE FROM public.god_tasks WHERE titulo LIKE 'qa-dummy-%';
```

**Teste de default `reactions` em `god_task_comments` (cobre AC5 + Q-3):**
```sql
-- Nota: coluna é 'author' (inglês), NÃO 'autor'
INSERT INTO public.god_task_comments (task_id, author, texto)
VALUES ('<uuid-valido>', 'test-qa', 'test content');
SELECT reactions FROM public.god_task_comments WHERE author = 'test-qa';
-- Esperado: [] (JSONB array vazio)
-- Cleanup: DELETE FROM public.god_task_comments WHERE author = 'test-qa';
```

**Teste de diff de índices pré/pós (cobre Q-6):**
```sql
-- Rodar antes da migration e guardar output; rodar depois e fazer diff.
SELECT indexname, indexdef FROM pg_indexes
WHERE schemaname = 'public'
  AND tablename IN ('god_tasks','god_task_subtasks','god_task_checklist',
                    'god_task_comments','god_task_dependencies','god_task_tags')
ORDER BY tablename, indexname;
-- Diff pós-migration deve mostrar +7 novos (idx_subtasks_clickup_id REMOVIDO, idx_god_task_subtasks_clickup_id ADICIONADO).
-- Se aparecer idx_subtasks_clickup_id E idx_god_task_subtasks_clickup_id juntos → DROP não funcionou → investigar.
```

**Verificação pós-PostgREST reload via API (cobre AC7):**
```bash
curl -s "https://knusqfbvhsqworzyhvip.supabase.co/rest/v1/god_tasks?select=id,due_date_ts,webhook_version&limit=1" \
  -H "apikey: <anon-key>" | jq .
# Esperado: JSON com chaves due_date_ts e webhook_version (mesmo que null).
# Se vier PGRST204 "column not found" → reload não pegou → restart API manual via dashboard.
```

---

## Riscos e mitigações

| Risco | Probabilidade | Mitigação |
|---|---|---|
| Supabase timeout durante ALTER em prod | Baixa (ADD COLUMN IF NOT EXISTS é O(1) no PG11+) | Aplicar em janela de manutenção; consultar `reltuples` antes |
| PostgREST serve colunas antigas após migration | Média | Executar `NOTIFY pgrst, 'reload schema';` obrigatório como etapa do checklist |
| Index creation lenta em `god_tasks` com muitas linhas | Baixa-média | Índices criados com `IF NOT EXISTS` em produção; monitorar `pg_stat_progress_create_index` |
| Dev aplica em `sql/migrations/` ao invés de `supabase/migrations/` | Baixa | Dev note explícito acima; somente `supabase/migrations/` é aplicado pelo Supabase CLI |

---

## Definition of Done

- [ ] AC1 verificado — migration rodou sem erro em prod
- [ ] AC2 verificado — query em `information_schema.columns` com `data_type` + `column_default` confirma todas as colunas e tipos
- [ ] AC3 verificado — `pg_indexes` confirma os 7 índices novos (diff pré/pós confirma sem duplicatas)
- [ ] AC4 verificado — migration rodada 2× sem erro
- [ ] AC5 verificado — defaults testados com INSERT
- [ ] AC6 verificado — CHECK constraint em `dep_type` rejeita `'invalid'` com `23514 check_violation` (teste com NOT NULL válidos, não apenas inserção isolada)
- [ ] AC7 verificado — schema cache recarregado, API REST responde com colunas novas (validado via `curl`)
- [ ] AC8 verificado — rollback testado em dev sem erro
- [ ] AC9 verificado — coexistência `dep_type`/`tipo` funcional: INSERT com só `dep_type` OK, INSERT com só `tipo` OK
- [ ] Pré-flight de duplicatas em `god_task_subtasks.clickup_id` passou (0 duplicatas antes de criar índice UNIQUE)
- [ ] Migration commitada em branch `feature/e0-s1-clickup-extensions` com PR cross-fork aberto: `kiaquo981/spalla-dashboard → case-company/spalla-dashboard:develop`
- [ ] PR revisado por @qa antes do merge
- [ ] Migration aplicada em prod
- [ ] `NOTIFY pgrst, 'reload schema';` executado em prod
- [ ] Smoke test passou em prod: `GET /api/clickup/command-center` responde 200 (ou status idêntico ao pré-migration)
- [ ] DoD do épico E0 atualizado: "Migration 1 aplicada ✓"

---

## Dependências e sequenciamento

**Depende de:** nenhuma — é a primeira story do épico E0.

**Bloqueia diretamente:**
- E0.S2 (pode rodar em paralelo no DBA, mas as stories subsequentes E0.S3/S4 dependem de ambas)
- E0.S5 (ClickUpClient) — pode começar em paralelo
- E0.S6 (`apply_task_snapshot`) — depende das colunas desta story existirem
- E0.S7 (endpoint bootstrap) — depende de E0.S6
- E0.S8 (CLI + execução real) — depende de E0.S7
- Épicos E1..E5 — todos esperam E0 completo

---

## Estimativa

**½–1 dia útil** (tarefa de DBA/backend — escrever a migration, aplicar, validar, PR).

Cenário low: ½ dia (schema aplica limpo, sem surpresa no cache).
Cenário high: 1 dia (Supabase timeout exige janela, cache exige restart manual coordenado com Mariza).
