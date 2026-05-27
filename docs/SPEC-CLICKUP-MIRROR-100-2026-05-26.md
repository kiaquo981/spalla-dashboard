# SPEC — ClickUp → Spalla Mirror 100% (Arquitetura técnica, one-way passive)

- **ID:** SPEC-CLICKUP-MIRROR-2026-05-26
- **Data:** 2026-05-26
- **Versão:** v2 (one-way mirror — push removido após decisão Kaique 2026-05-26)
- **Autor:** Orion (aiox-master)
- **Status:** Draft v2 — pronto para revalidação PO
- **Companion:** `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
- **Legado:** `docs/legacy/create-milestone-pause.md`

---

## 1. Arquitetura de alto nível

```
                     ┌────────────────────────────────────────────────┐
                     │  ClickUp Workspace Allin / team_id={CLICKUP_TEAM_ID}
                     │  Spaces · Folders · Lists · Views · Tasks ·    │
                     │  Comments · Attachments · TimeEntries ·         │
                     │  CustomFields · Members · Tags                  │
                     └───────────────┬──────────────────┬─────────────┘
                                     │                  │
                       (1) Webhook   │            (2) REST v2 GET-only
                       HMAC-SHA256   │              (bootstrap + reconcile)
                                     ▼                  ▲
┌────────────────────────────────────────────────────────────────────┐
│                  SPALLA BACKEND (14-APP-server.py)                 │
│  ┌─────────────────────────────────────────────────────────────┐   │
│  │  /api/clickup/webhook  ── HMAC ── dedupe ── activity_log    │   │
│  │                              │                              │   │
│  │  Event Router  ──┬──> EventHandler.task_*                   │   │
│  │                  ├──> EventHandler.comment_*                │   │
│  │                  ├──> EventHandler.attachment_*             │   │
│  │                  ├──> EventHandler.checklist_*              │   │
│  │                  ├──> EventHandler.time_*                   │   │
│  │                  ├──> EventHandler.custom_field_*           │   │
│  │                  └──> EventHandler.structure_* (space/folder/list/view) │
│  │                                                             │   │
│  │  /api/clickup/admin/{bootstrap-full|register-webhook|       │   │
│  │                       webhook-health|resync-structure|      │   │
│  │                       replay-event}                         │   │
│  │  /api/cron/clickup-reconcile  (15min)                       │   │
│  │  /api/cron/clickup-attachment-worker  (1min, downloads async)│  │
│  │                                                             │   │
│  │  LEGADO (disabled by env):                                  │   │
│  │    /api/clickup/create-milestone → 410 Gone                 │   │
│  │    /api/cron/sync-calendar-to-clickup → disabled            │   │
│  │    /api/clickup/push/<uuid> → removed from router           │   │
│  └─────────────────────────────────────────────────────────────┘   │
│                                                                    │
│                      ┌──────────────────────────┐                  │
│                      │ ClickUpClient (singleton)│                  │
│                      │  • READ-ONLY (GET only)  │                  │
│                      │  • Token bucket 90/min   │                  │
│                      │  • Backoff exponencial   │                  │
│                      │  • Compartilhado bootstrap + reconcile │    │
│                      └──────────────────────────┘                  │
└───────────────────────────────┬────────────────────────────────────┘
                                │
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│                       SUPABASE (Postgres)                          │
│  Espelho:                                                          │
│    god_spaces · god_folders · god_lists · god_views                │
│    god_tasks · god_task_subtasks · god_task_comments               │
│    god_task_attachments · god_task_assignees · god_task_checklist  │
│    god_task_dependencies · god_task_tags · god_task_time_entries   │
│    god_task_field_defs · god_task_field_values                     │
│  Operação:                                                         │
│    god_task_activity_log · god_clickup_webhooks · god_clickup_sync_state │
└───────────────────────────────┬────────────────────────────────────┘
                                │
                                ▼
                  ┌─────────────────────────┐
                  │ Supabase Storage        │
                  │  bucket: spalla-clickup │
                  │          -attachments   │
                  │  TTL signed URL: 1h     │
                  └─────────────────────────┘
                                │
                                ▼
┌────────────────────────────────────────────────────────────────────┐
│  SPALLA FRONTEND (11-APP-app.js · vanilla Alpine.js)               │
│   • Sidebar Space → Folder → List (árvore navegável)               │
│   • Drawer task read-only (comments timeline, attachments, etc)    │
│   • Botão "✏️ Editar no ClickUp" como única ação de escrita         │
│   • Página /views (lista de views espelhadas + tipo + link)        │
│   • Indicador de sync por task                                     │
│   • Live update via long-poll (timeout 25s server-side)            │
│   • /admin/clickup (health + replay + bootstrap status)            │
└────────────────────────────────────────────────────────────────────┘
```

**Diferença essencial vs v1 (bidirecional):**
- Sem `god_clickup_push_jobs`, sem worker de push, sem PG NOTIFY triggers
- Sem anti-loop (não há loop sem push)
- `ClickUpClient` é **read-only** (apenas métodos GET)
- Frontend não tem campos de escrita (drawer puramente leitura)

## 2. Modelo de dados — DDL completa

### 2.1 Extensões em tabelas existentes

```sql
-- god_tasks: campos ClickUp que faltavam
ALTER TABLE public.god_tasks
  ADD COLUMN IF NOT EXISTS due_date_ts          BIGINT,        -- epoch ms
  ADD COLUMN IF NOT EXISTS start_date_ts        BIGINT,
  ADD COLUMN IF NOT EXISTS time_estimate_ms     BIGINT,
  ADD COLUMN IF NOT EXISTS time_spent_ms        BIGINT,
  ADD COLUMN IF NOT EXISTS archived             BOOLEAN DEFAULT false,
  ADD COLUMN IF NOT EXISTS clickup_status_id    VARCHAR(50),
  ADD COLUMN IF NOT EXISTS clickup_status_label VARCHAR(50),
  ADD COLUMN IF NOT EXISTS clickup_list_id      VARCHAR(50),
  ADD COLUMN IF NOT EXISTS clickup_folder_id    VARCHAR(50),
  ADD COLUMN IF NOT EXISTS clickup_parent_id    VARCHAR(50),
  ADD COLUMN IF NOT EXISTS last_event_id        VARCHAR(150),  -- detecta replay
  ADD COLUMN IF NOT EXISTS webhook_version      INT DEFAULT 0; -- incrementa a cada webhook IN

CREATE INDEX IF NOT EXISTS idx_god_tasks_clickup_list_id   ON public.god_tasks (clickup_list_id);
CREATE INDEX IF NOT EXISTS idx_god_tasks_clickup_folder_id ON public.god_tasks (clickup_folder_id);
CREATE INDEX IF NOT EXISTS idx_god_tasks_archived          ON public.god_tasks (archived) WHERE archived = false;

-- god_task_subtasks
ALTER TABLE public.god_task_subtasks
  ADD COLUMN IF NOT EXISTS clickup_id          VARCHAR(50),
  ADD COLUMN IF NOT EXISTS clickup_synced_at   TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS clickup_status      TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_subtasks_clickup_id
  ON public.god_task_subtasks (clickup_id) WHERE clickup_id IS NOT NULL;

-- god_task_checklist
ALTER TABLE public.god_task_checklist
  ADD COLUMN IF NOT EXISTS clickup_id                  VARCHAR(50),
  ADD COLUMN IF NOT EXISTS clickup_checklist_group_id  VARCHAR(50),
  ADD COLUMN IF NOT EXISTS assignee_id                 VARCHAR(50);
CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_checklist_clickup_id
  ON public.god_task_checklist (clickup_id) WHERE clickup_id IS NOT NULL;

-- god_task_comments
ALTER TABLE public.god_task_comments
  ADD COLUMN IF NOT EXISTS clickup_comment_id  VARCHAR(50),
  ADD COLUMN IF NOT EXISTS parent_comment_id   VARCHAR(50),
  ADD COLUMN IF NOT EXISTS resolved            BOOLEAN DEFAULT false,
  ADD COLUMN IF NOT EXISTS reactions           JSONB DEFAULT '[]'::JSONB,
  ADD COLUMN IF NOT EXISTS assignee            TEXT,
  ADD COLUMN IF NOT EXISTS mentions            TEXT[],
  ADD COLUMN IF NOT EXISTS edited_at           TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS raw                 JSONB;
CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_comments_clickup_id
  ON public.god_task_comments (clickup_comment_id) WHERE clickup_comment_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_god_task_comments_task_id
  ON public.god_task_comments (task_id);

-- god_task_dependencies
ALTER TABLE public.god_task_dependencies
  ADD COLUMN IF NOT EXISTS clickup_dep_id VARCHAR(50),
  ADD COLUMN IF NOT EXISTS dep_type       TEXT
       CHECK (dep_type IN ('blocking','waiting_on'));

-- god_task_tags
ALTER TABLE public.god_task_tags
  ADD COLUMN IF NOT EXISTS clickup_tag_name VARCHAR(100),
  ADD COLUMN IF NOT EXISTS cor              VARCHAR(20);
```

### 2.2 Tabelas novas

```sql
-- ============================================================
-- god_folders (entidade nova — Space → Folder → List espelha ClickUp)
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_folders (
  id                 VARCHAR(50) PRIMARY KEY,
  space_id           VARCHAR(50) NOT NULL REFERENCES public.god_spaces(id),
  clickup_folder_id  VARCHAR(50) UNIQUE,
  nome               VARCHAR(200) NOT NULL,
  ordem              SMALLINT DEFAULT 0,
  ativo              BOOLEAN DEFAULT true,
  raw                JSONB,
  created_at         TIMESTAMPTZ DEFAULT NOW(),
  updated_at         TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_god_folders_space_id ON public.god_folders (space_id);
ALTER TABLE public.god_lists ADD COLUMN IF NOT EXISTS folder_id VARCHAR(50) REFERENCES public.god_folders(id);

-- ============================================================
-- god_task_assignees (M:N — substitui responsavel TEXT)
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_task_assignees (
  task_id     UUID NOT NULL REFERENCES public.god_tasks(id) ON DELETE CASCADE,
  member_id   VARCHAR(50) NOT NULL REFERENCES public.spalla_members(id),
  role        TEXT NOT NULL DEFAULT 'assignee'
              CHECK (role IN ('assignee','watcher')),
  assigned_at TIMESTAMPTZ DEFAULT NOW(),
  PRIMARY KEY (task_id, member_id, role)
);
CREATE INDEX IF NOT EXISTS idx_god_task_assignees_member ON public.god_task_assignees (member_id);

-- ============================================================
-- god_task_attachments
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_task_attachments (
  id                      UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  task_id                 UUID NOT NULL REFERENCES public.god_tasks(id) ON DELETE CASCADE,
  clickup_attachment_id   VARCHAR(50) UNIQUE,
  filename                TEXT NOT NULL,
  mime                    TEXT,
  size_bytes              BIGINT,
  storage_path            TEXT,
  clickup_url             TEXT,
  uploaded_by             VARCHAR(50) REFERENCES public.spalla_members(id),
  uploaded_at             TIMESTAMPTZ DEFAULT NOW(),
  download_status         TEXT DEFAULT 'pending'
                          CHECK (download_status IN ('pending','downloaded','failed','too_large')),
  raw                     JSONB
);
CREATE INDEX IF NOT EXISTS idx_god_task_attachments_task_id ON public.god_task_attachments (task_id);
CREATE INDEX IF NOT EXISTS idx_god_task_attachments_pending
  ON public.god_task_attachments (download_status) WHERE download_status = 'pending';

-- ============================================================
-- god_task_time_entries
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_task_time_entries (
  id                  UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  task_id             UUID NOT NULL REFERENCES public.god_tasks(id) ON DELETE CASCADE,
  clickup_entry_id    VARCHAR(50) UNIQUE,
  member_id           VARCHAR(50) REFERENCES public.spalla_members(id),
  start_ms            BIGINT NOT NULL,
  end_ms              BIGINT,
  duration_ms         BIGINT,
  description         TEXT,
  billable            BOOLEAN DEFAULT false,
  raw                 JSONB,
  created_at          TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_god_task_time_entries_task   ON public.god_task_time_entries (task_id);
CREATE INDEX IF NOT EXISTS idx_god_task_time_entries_member ON public.god_task_time_entries (member_id);

-- ============================================================
-- god_views (espelho de Views do ClickUp)
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_views (
  id              VARCHAR(50) PRIMARY KEY,
  clickup_view_id VARCHAR(50) UNIQUE,
  parent_type     TEXT NOT NULL CHECK (parent_type IN ('space','folder','list')),
  parent_id       VARCHAR(50) NOT NULL,
  nome            VARCHAR(200) NOT NULL,
  tipo            TEXT NOT NULL CHECK (tipo IN (
                    'list','board','calendar','gantt','table','timeline',
                    'workload','activity','map','chat','doc','embed',
                    'form','whiteboard','mind_map')),
  config          JSONB,             -- filtros, agrupamentos, colunas, etc
  visivel_no_spalla BOOLEAN DEFAULT true,  -- v1 só lista; v2 pode renderizar
  ordem           SMALLINT DEFAULT 0,
  ativo           BOOLEAN DEFAULT true,
  raw             JSONB,
  created_at      TIMESTAMPTZ DEFAULT NOW(),
  updated_at      TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_god_views_parent ON public.god_views (parent_type, parent_id);

-- ============================================================
-- god_task_activity_log (audit raw + dedupe + replay)
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_task_activity_log (
  id                BIGSERIAL PRIMARY KEY,
  task_id           UUID REFERENCES public.god_tasks(id),
  clickup_task_id   VARCHAR(50),
  event_type        TEXT NOT NULL,
  event_id          VARCHAR(150) UNIQUE NOT NULL,
  source            TEXT NOT NULL DEFAULT 'webhook'
                    CHECK (source IN ('webhook','reconcile','bootstrap','manual')),
  payload           JSONB NOT NULL,
  received_at       TIMESTAMPTZ DEFAULT NOW(),
  processed_at      TIMESTAMPTZ,
  outcome           TEXT,              -- 'applied','no_op','error','deduped'
  error             TEXT,
  latency_ms        INT
);
CREATE INDEX IF NOT EXISTS idx_activity_log_task         ON public.god_task_activity_log (task_id);
CREATE INDEX IF NOT EXISTS idx_activity_log_clickup_task ON public.god_task_activity_log (clickup_task_id);
CREATE INDEX IF NOT EXISTS idx_activity_log_received     ON public.god_task_activity_log (received_at DESC);
CREATE INDEX IF NOT EXISTS idx_activity_log_outcome      ON public.god_task_activity_log (outcome) WHERE outcome = 'error';

-- ============================================================
-- god_clickup_webhooks
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_clickup_webhooks (
  id                  UUID DEFAULT gen_random_uuid() PRIMARY KEY,
  clickup_webhook_id  VARCHAR(50) UNIQUE NOT NULL,
  team_id             VARCHAR(50) NOT NULL,
  endpoint_url        TEXT NOT NULL,
  events              TEXT[] NOT NULL,
  secret_hash         TEXT NOT NULL,
  status              TEXT DEFAULT 'active'
                      CHECK (status IN ('active','degraded','failing','retired')),
  last_event_at       TIMESTAMPTZ,
  last_ping_at        TIMESTAMPTZ,
  fail_count          INT DEFAULT 0,
  created_at          TIMESTAMPTZ DEFAULT NOW(),
  updated_at          TIMESTAMPTZ DEFAULT NOW()
);

-- ============================================================
-- god_clickup_sync_state (watermark do reconciler + bootstrap progress)
-- ============================================================
CREATE TABLE IF NOT EXISTS public.god_clickup_sync_state (
  scope               TEXT NOT NULL CHECK (scope IN ('global','list','folder','space','bootstrap')),
  scope_id            VARCHAR(50) NOT NULL,
  last_synced_at_ms   BIGINT NOT NULL DEFAULT 0,
  last_run_at         TIMESTAMPTZ,
  last_error          TEXT,
  events_replayed     INT DEFAULT 0,
  metadata            JSONB,           -- progress detalhado do bootstrap
  PRIMARY KEY (scope, scope_id)
);
```

**Nota explícita:** `god_clickup_push_jobs` da v1 do SPEC **NÃO é criada**. Push está fora do escopo.

### 2.3 RLS

```sql
DO $$ DECLARE t TEXT;
BEGIN
  FOR t IN SELECT unnest(ARRAY[
    'god_folders','god_views','god_task_assignees','god_task_attachments',
    'god_task_time_entries','god_task_activity_log',
    'god_clickup_webhooks','god_clickup_sync_state']) LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$DROP POLICY IF EXISTS "%1$s: read" ON public.%1$I$p$, t);
    EXECUTE format($p$CREATE POLICY "%1$s: read" ON public.%1$I FOR SELECT USING (auth.role() = 'authenticated')$p$, t);
  END LOOP;
END $$;
```

## 3. Contratos de webhook (ClickUp → Spalla)

### 3.1 Endpoint público

```
POST  https://<spalla-host>/api/clickup/webhook
Headers:
  Content-Type: application/json
  X-Signature: <hex HMAC-SHA256 do body usando CLICKUP_WEBHOOK_SECRET>
Body: JSON payload do ClickUp (formato oficial)
```

### 3.2 Pipeline de processamento

```
1. Ler body bruto (bytes) ANTES de json.loads — HMAC precisa do bytes original
2. Calcular HMAC-SHA256(secret, body) → comparar com header em constant time
   • Fail: 401 + log security event (NÃO retornar 200)
3. json.loads(body) → extrair webhook_id, event, history_items, task_id
4. event_id = f"{webhook_id}:{history_items[0].get('id') or event}:{task_id}"
5. INSERT em god_task_activity_log (event_id UNIQUE → segundo POST falha sem efeito)
   • Conflict → return 200 {deduped: true}
6. Resolve god_task: SELECT id FROM god_tasks WHERE operon_id = task_id LIMIT 1
   • Pode não existir (taskCreated) — handler decide
7. Dispatch para EventHandler.<event>(payload, god_task_id_or_None)
8. UPDATE activity_log: processed_at=NOW(), outcome=..., latency_ms=...
9. Return 200 {ok: true, outcome: ...}
```

### 3.3 Mapeamento de eventos → handler

| Evento ClickUp | Handler | Tabelas tocadas |
|---|---|---|
| `taskCreated` | `task_created` | `god_tasks` (INSERT) + assignees + tags |
| `taskUpdated` | `task_updated` | `god_tasks` (UPDATE titulo, descricao) |
| `taskStatusUpdated` | `task_status_updated` | `god_tasks.status` |
| `taskPriorityUpdated` | `task_priority_updated` | `god_tasks.prioridade` |
| `taskAssigneeUpdated` | `task_assignee_updated` | `god_task_assignees` diff |
| `taskDueDateUpdated` | `task_due_updated` | `god_tasks.due_date_ts` |
| `taskStartDateUpdated` | `task_start_updated` | `god_tasks.start_date_ts` |
| `taskTimeEstimateUpdated` | `task_estimate_updated` | `god_tasks.time_estimate_ms` |
| `taskTimeTrackedUpdated` | `task_time_tracked` | `god_task_time_entries` upsert |
| `taskMoved` | `task_moved` | `god_tasks.clickup_list_id` + `list_id` + `folder_id` |
| `taskDeleted` | `task_deleted` | `god_tasks.archived=true` |
| `taskTagUpdated`/`Removed` | `task_tag_changed` | `god_task_tag_relations` diff |
| `taskCustomFieldUpdated` | `task_custom_field` | `god_task_field_values` upsert (+ `field_defs` se novo) |
| `taskCommentPosted`/`Updated`/`Deleted` | `comment_*` | `god_task_comments` |
| `taskAttachmentPosted` | `attachment_posted` | `god_task_attachments` + queue download |
| `taskChecklist*` (6 eventos) | `checklist_*` | `god_task_checklist` |
| `listCreated`/`Updated`/`Deleted` | `list_*` | `god_lists` |
| `folderCreated`/`Updated`/`Deleted` | `folder_*` | `god_folders` |
| `spaceCreated`/`Updated`/`Deleted` | `space_*` | `god_spaces` |

**Anti-loop não é necessário** — Spalla não escreve no ClickUp, então não há eventos disparados por nós mesmos.

## 4. Bootstrap inicial (carga única)

### 4.1 Endpoint

```
POST /api/clickup/admin/bootstrap-full
  Auth: check_auth_any() + role admin
  Query:
    team_id={CLICKUP_TEAM_ID}      (default: env var)
    dry_run=true|false             (default: false)
    scope=full|structure_only      (default: full)
  Body: vazio
  Response: { job_id, started_at, estimated_duration_min }
  (processamento async — consultar progresso em /admin/clickup)
```

### 4.2 Sequência ordenada

```python
def bootstrap_full(team_id, dry_run=False, scope='full'):
    job_id = uuid4()
    state = sync_state.start('bootstrap', job_id, metadata={'team_id': team_id})

    # 1. Members (uma chamada)
    members = clickup.get_team(team_id)['members']
    upsert_members(members, dry_run)
    state.checkpoint('members', count=len(members))

    # 2. Spaces (uma chamada)
    spaces = clickup.list_spaces(team_id)
    upsert_spaces(spaces, dry_run)
    state.checkpoint('spaces', count=len(spaces))

    # 3. Folders + Lists (uma chamada por space)
    for space in spaces:
        folders = clickup.list_folders(space['id'])
        upsert_folders(folders, space_id=space['id'], dry_run=dry_run)

        # Lists folderless
        folderless = clickup.list_folderless_lists(space['id'])
        upsert_lists(folderless, space_id=space['id'], folder_id=None, dry_run=dry_run)

        # Lists em folders
        for folder in folders:
            lists = clickup.list_lists(folder['id'])
            upsert_lists(lists, space_id=space['id'], folder_id=folder['id'], dry_run=dry_run)

    state.checkpoint('structure')

    # 4. Views (paralelo por parent)
    for parent in iter_view_parents():  # spaces + folders + lists
        views = clickup.list_views(parent['type'], parent['id'])
        upsert_views(views, parent, dry_run)
    state.checkpoint('views')

    if scope == 'structure_only':
        state.finish(); return

    # 5. Custom Field Defs (uma chamada por list)
    for lst in iter_lists():
        defs = clickup.list_custom_fields(lst['id'])
        upsert_field_defs(defs, list_id=lst['id'], dry_run=dry_run)
    state.checkpoint('field_defs')

    # 6. Tasks (paginado por list, batch 100)
    for lst in iter_lists():
        page = 0
        while True:
            tasks = clickup.list_tasks(lst['id'], page=page,
                                       include_closed=True, subtasks=True)
            if not tasks: break
            for t in tasks:
                # Reusa o pipeline do webhook (apply_task_snapshot)
                apply_task_snapshot(t, source='bootstrap', dry_run=dry_run)
            state.increment('tasks', delta=len(tasks))
            page += 1

    state.checkpoint('tasks')

    # 7. Comments, time entries (por task, paralelizado em pool)
    for task in iter_tasks_with_operon_id():
        comments = clickup.list_comments(task['operon_id'])
        upsert_comments(comments, task_id=task['id'], dry_run=dry_run)

        time_entries = clickup.list_time_entries(team_id, task_id=task['operon_id'])
        upsert_time_entries(time_entries, task_id=task['id'], dry_run=dry_run)
    state.checkpoint('comments_time')

    # 8. Attachments (enfileirar download — async worker baixa depois)
    for task in iter_tasks_with_operon_id():
        for att in task.get('attachments', []):
            upsert_attachment(att, task_id=task['id'], status='pending', dry_run=dry_run)
    state.checkpoint('attachments_queued')

    # 9. Auto-register webhook (se não dry_run)
    if not dry_run:
        register_webhook()

    state.finish()
```

### 4.3 Idempotência

Toda chamada de upsert usa `ON CONFLICT (clickup_*_id) DO UPDATE`. Rodar `bootstrap-full` 2× consecutivas produz mesmo estado final.

### 4.4 Performance esperada

| Workspace Allin (estimativa) | Tempo |
|---|---|
| 4 spaces | <1s |
| ~10 folders | <2s |
| ~50 lists | <5s |
| ~200 views | <30s (paralelo) |
| ~5000 tasks (paginado batch 100) | ~30-45min (rate limit) |
| Comments + time (loop por task) | ~30-45min |
| Attachments (queue só) | <2min |
| **Total esperado:** | **~1h30 a 2h** |

Bate com RNF-3 (≤2h).

### 4.5 Dry run

`dry_run=true`: percorre tudo, conta tudo, **não escreve em god_***. Retorna JSON com contagens previstas:
```json
{
  "members": 6,
  "spaces": 4,
  "folders": 12,
  "lists": 54,
  "views": 187,
  "tasks": 4823,
  "comments": 12440,
  "attachments": 891,
  "time_entries": 2100,
  "estimated_real_run_duration_min": 95
}
```

## 5. Reconciliação periódica

### 5.1 Endpoint

```
POST /api/cron/clickup-reconcile
  Auth: X-Cron-Secret header == CRON_SECRET
  Body: { "scope": "all" | "list", "scope_id": "..." }
```

### 5.2 Algoritmo

```python
def reconcile_all():
    lists = supabase.from_('god_lists').select('id, clickup_list_id')\
        .not_('clickup_list_id', 'is', None).execute().data

    for lst in lists:
        state = get_sync_state('list', lst['clickup_list_id'])
        last_ms = state['last_synced_at_ms']
        try:
            tasks = clickup.list_tasks(
                list_id=lst['clickup_list_id'],
                date_updated_gt=last_ms,
                include_closed=True, subtasks=True)
            max_ms = last_ms
            for t in tasks:
                # MESMO pipeline do webhook (idempotente)
                apply_task_snapshot(t, source='reconcile')
                max_ms = max(max_ms, int(t.get('date_updated', 0)))
            update_sync_state('list', lst['clickup_list_id'], max_ms,
                              events_replayed=len(tasks))
        except Exception as e:
            update_sync_state('list', lst['clickup_list_id'], last_ms,
                              error=str(e))
```

`apply_task_snapshot(t, source)` é a função compartilhada por **bootstrap + reconcile + webhook**. Garante consistência.

### 5.3 Cadência

| Modo | Cadência | Quando |
|---|---|---|
| Incremental | 15min | Sempre |
| Full (ignora watermark) | Domingo 03:00 | Domingo (recaptura custom field defs também) |
| Sob demanda | manual | Admin clica `Force resync` em `/admin/clickup` |

### 5.4 Rate limit

Reconciler é o **único** consumidor de rate limit ClickUp em regime normal (sem webhook IN não conta). Token bucket compartilhado com bootstrap (90/min, deixa 10/min de folga pra admin).

## 6. Auto-registro e health

### 6.1 Bootstrap de webhook

`POST /api/clickup/admin/register-webhook`:

```python
def register_webhook():
    secret = secrets.token_urlsafe(32)
    endpoint = f"{PUBLIC_BASE_URL}/api/clickup/webhook"
    events = ALL_EVENTS  # constante com ~25 eventos

    # Limpar antigos
    existing = clickup.list_webhooks()
    for w in existing.get('webhooks', []):
        if w.get('endpoint', '').startswith(PUBLIC_BASE_URL):
            clickup.delete_webhook(w['id'])

    result = clickup.register_webhook(endpoint=endpoint, events=events, secret=secret)

    supabase.from_('god_clickup_webhooks').insert({
        'clickup_webhook_id': result['id'],
        'team_id': CLICKUP_TEAM_ID,
        'endpoint_url': endpoint,
        'events': events,
        'secret_hash': hashlib.sha256(secret.encode()).hexdigest(),
    }).execute()

    return {
        'webhook_id': result['id'],
        'secret': secret,
        'remember': 'set CLICKUP_WEBHOOK_SECRET in env'
    }
```

### 6.2 Health monitor

`GET /api/clickup/admin/webhook-health`:

```json
{
  "webhook": {
    "id": "...",
    "endpoint_url": "...",
    "status": "active",
    "last_event_at": "2026-05-26T14:32:01Z",
    "seconds_since_last_event": 12,
    "fail_count": 0
  },
  "events_last_hour": 143,
  "errors_last_hour": 0,
  "reconcile": {
    "last_run_at": "2026-05-26T14:30:00Z",
    "lists_synced": 12,
    "events_replayed": 0
  },
  "bootstrap": {
    "last_run_at": "2026-05-26T08:00:00Z",
    "status": "finished",
    "events_replayed": 17204
  }
}
```

Cron `clickup-watchdog` (5min):
- Se `seconds_since_last_event > 3600` → `status='degraded'`, dispara re-registro.
- Se `fail_count >= 5` → `status='failing'`, alerta (Discord webhook).

## 7. Anexos — pipeline de download

```
Webhook taskAttachmentPosted OU bootstrap detecta anexo
  └─> INSERT god_task_attachments (download_status='pending')
  └─> Se webhook + size <= 5MB:
        - download inline no handler
        - PUT no Supabase Storage
        - UPDATE storage_path + download_status='downloaded'
      Else:
        - Worker /api/cron/clickup-attachment-worker (1min) processa pendentes
        - 10 paralelos máx, timeout 30s/anexo
        - >100MB marca too_large (mostra link ClickUp CDN apenas)
```

Bucket: `spalla-clickup-attachments`, path: `{task_id}/{clickup_attachment_id}/{filename}`.

Frontend acessa via signed URL gerada pelo backend (`GET /api/attachments/{id}/url?ttl=3600`).

## 8. Frontend — diffs em `11-APP-app.js`

### 8.1 Pontos de mudança

| Função/seção | Mudança |
|---|---|
| **Sidebar nova** | Árvore Space → Folder → List (RF-72). Recolhível, com contadores. Lê de `god_spaces`/`god_folders`/`god_lists`. |
| `taskDrawerOpen(task)` | Carrega comments/attachments/assignees/checklist/time/deps/custom-fields via `GET /api/tasks/{id}/full`. **Tudo read-only.** |
| Botões de escrita no drawer | **Removidos.** Em seu lugar: ícone `✏️ Editar no ClickUp` que abre `task.clickup_url` (web, não deep-link `clickup://`). |
| `loadCommandCenterData()` | Continua existindo, passa a ler dos `god_*` (não live ClickUp pull). |
| Polling | `setInterval` 10s → `GET /api/tasks/{id}/changes?since=...` com timeout 25s no servidor (long-poll) |
| Indicador sync | Lê `god_tasks.clickup_synced_at` + último `outcome` em `god_task_activity_log`. Verde se <60s + applied; amarelo se 60s-15min ou no_op; vermelho se erro ou >15min |
| Página `/views` (nova) | Lista todas as `god_views` agrupadas por parent. Cada item: nome, tipo, link "Abrir no ClickUp". v1 não renderiza visual da view. |
| Página `/admin/clickup` (nova) | Health webhook + bootstrap status + replay de eventos com erro + force resync |

### 8.2 Novos endpoints REST do Spalla (read-only)

| Método | Path | Função |
|---|---|---|
| `GET` | `/api/tasks/{id}/full` | Task + comments + attachments + assignees + checklist + time + deps + custom fields |
| `GET` | `/api/tasks/{id}/changes?since={ts}` | Delta (long-poll, server timeout 25s) |
| `GET` | `/api/structure/tree` | Árvore Space → Folder → List pra sidebar |
| `GET` | `/api/views?parent_type={t}&parent_id={id}` | Lista views espelhadas |
| `GET` | `/api/attachments/{id}/url` | Signed URL temporária |
| `GET` | `/api/admin/clickup/health` | Health dashboard |
| `POST` | `/api/admin/clickup/bootstrap-full` | Dispara bootstrap |
| `POST` | `/api/admin/clickup/replay/{event_id}` | Reprocessa evento marcado como erro |
| `POST` | `/api/admin/clickup/resync-structure` | Recarrega só estrutura (sem tasks) |
| `POST` | `/api/admin/clickup/force-reconcile/{list_id}` | Force reconcile manual |

### 8.3 Endpoints removidos/depreciados

| Path | Estado |
|---|---|
| `POST /api/clickup/push/<task_uuid>` | **Removido do roteador** — função preservada com `@deprecated` |
| `POST /api/clickup/create-milestone` | Retorna **`410 Gone`** se `LEGACY_CREATE_MILESTONE=false` (default) |
| `POST /api/cron/sync-calendar-to-clickup` | **Disabled** por `CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED=false` (default) |

Detalhes em `docs/legacy/create-milestone-pause.md`.

## 9. Segurança

| Item | Implementação |
|---|---|
| Webhook HMAC | `hmac.compare_digest(hmac.new(secret, body, sha256).hexdigest(), header)` |
| Admin endpoints | `check_auth_any()` + role `admin` |
| RLS | `authenticated` lê, `service_role` escreve |
| Secret rotation | Comando admin gera novo + atualiza ClickUp + atualiza env (manual ou Railway API) |
| Attachment validation | MIME allowlist permissivo (todos exceto executáveis); deny `.exe/.sh/.bat`; tamanho máx 100MB |
| Signed URLs | TTL 1h, escopadas por task_id |
| Audit | Todo evento entra em `god_task_activity_log` antes de processar |
| Permission to fail | Erros não derrubam handler — logam em `outcome=error` + alertam mas continuam processando próximo evento |

## 10. Observabilidade

### 10.1 Métricas (struct logging JSON)

```json
{
  "ts": "2026-05-26T14:33:12.123Z",
  "level": "INFO",
  "evt": "clickup.webhook.handled",
  "event_type": "taskCommentPosted",
  "event_id": "wh_abc123:hist_456:task_xyz",
  "task_id": "uuid-...",
  "clickup_task_id": "9hxabc",
  "latency_ms": 142,
  "outcome": "applied",
  "tables_touched": ["god_task_comments"]
}
```

### 10.2 Dashboard `/admin/clickup`

- Status webhook (verde/amarelo/vermelho)
- Bootstrap: último run + status + contadores
- Eventos/hora últimas 24h (gráfico de barras)
- Latência p50/p95/p99
- Erros últimas 24h com botão `Replay`
- Reconciler: última run + lists com erro
- Force resync por list

### 10.3 Alertas

Discord webhook em:
- Webhook fail_count >= 5
- Reconciler erro em >3 lists simultaneamente
- HMAC mismatch (possível ataque)
- Bootstrap falhou ou >150% do tempo estimado

## 11. Plano de migração detalhado

### 11.1 Sequência de migrations

```
20260527010000_clickup_mirror_extensions.sql      # RF-01..06 ALTER TABLE
20260527010100_clickup_mirror_new_tables.sql      # RF-10..17 CREATE TABLE (sem push_jobs)
20260527010200_clickup_mirror_rls.sql             # RLS policies
20260527010300_clickup_mirror_backfill.sql        # responsavel → assignees
20260527010400_clickup_mirror_indexes.sql         # índices de performance pra bootstrap
```

**Nota:** v1 da SPEC tinha migration `_triggers.sql` (PG NOTIFY pro push). **Removida** — sem push, sem triggers.

### 11.2 Backfill

```sql
INSERT INTO public.god_task_assignees (task_id, member_id, role)
SELECT t.id, m.id, 'assignee'
FROM public.god_tasks t
JOIN public.spalla_members m
  ON LOWER(t.responsavel) = LOWER(m.nome_curto)
  OR LOWER(t.responsavel) = LOWER(m.clickup_username)
WHERE t.responsavel IS NOT NULL
ON CONFLICT DO NOTHING;
```

Após Fase 5, `responsavel TEXT` pode virar **VIEW computada** sobre `god_task_assignees` pra retrocompatibilidade.

### 11.3 Cutover

1. **Deploy schema (Fase 0)** — zero impacto, só adiciona.
2. **Dry-run bootstrap** — `bootstrap-full?dry_run=true` → confere contagens previstas.
3. **Bootstrap real** em janela de manutenção (≤2h) — popula tabelas espelho com estado atual do Allin.
4. **Deploy webhook handler novo (Fase 1)** — endpoint antigo continua respondendo.
5. **Auto-registrar webhook** ClickUp com lista completa de eventos (RF-40).
6. **Frontend opt-in por feature flag** `?clickup_mirror=v2` — Mariza testa, depois geral.
7. **Fase 4 (legacy):** desligar create-milestone + cron Calendar via env, abrir issue legacy.
8. **Validação:** dogfood 7 dias, comparar com ClickUp em sample audit.

## 12. Testes

### 12.1 Unit
- HMAC válido/inválido/timing-safe
- Cada `EventHandler.<type>` com fixtures de payload ClickUp real
- Dedupe por event_id
- `apply_task_snapshot` idempotente (chamar 3× = mesmo estado final)

### 12.2 Integração
- Mock server ClickUp respondendo eventos completos
- Bootstrap full em fixture (10 spaces, 50 lists, 500 tasks) — verifica idempotência rodando 2×
- Reconciler com 100 tasks com timestamps misturados

### 12.3 Carga
- 1k webhooks/min × 5min sustentado — latência p99 ≤500ms
- 50 lists × 100 tasks reconciliação em ≤2min
- Bootstrap completo em workspace simulado de 5k tasks ≤2h

### 12.4 E2E (golden path)
1. Bootstrap em workspace real Allin → contagens batem com ClickUp
2. Crio task no ClickUp → aparece no Spalla
3. Comento no ClickUp → aparece no drawer
4. Anexo no ClickUp → baixado e visível via signed URL
5. Marco checklist no ClickUp → checked no Spalla (read-only)
6. Mudo assignee → atualiza
7. Mato webhook 30min, faço 5 changes no ClickUp, religo → reconciler captura
8. Crio list nova no ClickUp → sidebar Spalla mostra ≤5s

## 13. Variáveis de ambiente

```
# Já existentes
CLICKUP_API_TOKEN=pk_...
CLICKUP_MENTORADOS_FOLDER_ID=90117882229
PUBLIC_BASE_URL=https://spalla-...
CRON_SECRET=...

# Novas
CLICKUP_TEAM_ID=...                                  # team ID Allin
CLICKUP_WEBHOOK_SECRET=...                           # gerado pelo register-webhook
SUPABASE_STORAGE_BUCKET=spalla-clickup-attachments
RECONCILE_INTERVAL_MIN=15
ATTACHMENT_MAX_SYNC_MB=5
ATTACHMENT_MAX_TOTAL_MB=100
BOOTSTRAP_DRY_RUN=false                              # override em primeira execução real

# Flags legado (default: false = pausado)
LEGACY_CREATE_MILESTONE=false
CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED=false
```

## 14. Decisões abertas (espelho do PRD §11)

| ID | Recomendação técnica |
|---|---|
| D-1 | **Long-poll** (`GET /api/tasks/{id}/changes?since=...` com timeout 25s no servidor) — simples, sem dep nova. SSE em fase 2 se latência apertar. |
| D-2 | **N/A** — sem push, sem fila. |
| D-3 | **Supabase Storage** (decidido por Kaique 2026-05-26). |
| D-4 | **`god_folders` como entidade** (decidido por Kaique 2026-05-26). |
| D-5 | **apscheduler embarcado no backend Python** — cron nativo do backend. Vercel cron é frágil pra jobs >10s. |
| D-6 | **Bootstrap em janela de manutenção** (1-2h). Operação contínua paralela traz risco de duplicar evento entre bootstrap e webhook IN. |

## 15. Arquivos a tocar (mapa)

```
supabase/migrations/
  20260527010000_clickup_mirror_extensions.sql   [NEW]
  20260527010100_clickup_mirror_new_tables.sql   [NEW]
  20260527010200_clickup_mirror_rls.sql          [NEW]
  20260527010300_clickup_mirror_backfill.sql     [NEW]
  20260527010400_clickup_mirror_indexes.sql      [NEW]

app/backend/
  14-APP-server.py                                [EDIT — webhook expandido + endpoints novos + legacy 410]
  clickup_client.py                               [NEW — wrapper API v2 read-only]
  clickup_events.py                               [NEW — EventHandler classes]
  clickup_bootstrap.py                            [NEW — bootstrap-full handler]
  clickup_reconcile.py                            [NEW — reconciler]
  clickup_attachment_worker.py                    [NEW — download anexos async]
  clickup_admin.py                                [NEW — register/health/replay/resync]
  clickup_apply.py                                [NEW — apply_task_snapshot compartilhada]

app/frontend/
  11-APP-app.js                                   [EDIT — drawer read-only, sidebar tree, polling, /views, /admin]
  10-APP-index.html                               [EDIT — cache-bust + rotas novas]
  admin/clickup.html                              [NEW — dashboard health + bootstrap status]
  views/index.html                                [NEW — lista de views espelhadas]

scripts/
  clickup_bootstrap_cli.py                        [NEW — comando one-shot dry-run + real]

docs/
  PRD-CLICKUP-MIRROR-100-2026-05-26.md            [v2 deste arquivo PRD]
  SPEC-CLICKUP-MIRROR-100-2026-05-26.md           [v2 deste arquivo SPEC]
  RUNBOOK-CLICKUP-MIRROR.md                       [NEW — operação: rotacionar secret, replay, etc]
  legacy/
    create-milestone-pause.md                     [NEW — decisão de pausa + reativação]
```

## 16. Definition of Done

- [ ] 25/25 eventos webhook cobertos com testes unit + fixture real
- [ ] HMAC validado em todas as requisições
- [ ] Bootstrap inicial completo populou 100% do workspace Allin (contagens batem com ClickUp em sample audit)
- [ ] Reconciler rodando 15min sem erro por 7 dias
- [ ] Anexos baixando + acessíveis via signed URL
- [ ] Frontend drawer mostra TUDO (comments/attachments/assignees/checklist/time/deps/custom/tags/watchers) — **tudo read-only**
- [ ] Sidebar Space → Folder → List funciona, recolhível, com contadores
- [ ] Página `/views` lista todas as views do Allin com tipo e link
- [ ] Operador (Mariza) completa fluxo de **leitura** de 1 dia sem abrir ClickUp em sample audit
- [ ] `/admin/clickup` mostra health verde + métricas + bootstrap status
- [ ] Endpoint legado `create-milestone` retorna `410 Gone` com header `X-Spalla-Hint`
- [ ] Issue GitHub `case-company/spalla-dashboard` com label `legacy` aberta apontando pra `docs/legacy/create-milestone-pause.md`
- [ ] Runbook escrito + 1 dry-run de rotação de secret
- [ ] Load test 1k webhooks/min passou
- [ ] Zero erro `429` em 1 semana de operação

---

**Próximo passo:** rodar `@po *validate-prd` v2 + abrir 5 épicos (Fase 0..5) via `@pm`.
