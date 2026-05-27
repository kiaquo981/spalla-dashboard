-- =============================================================================
-- Migration: ClickUp Mirror — New Tables (Story E0.S2, Migration 2/5)
-- Data: 2026-05-27
-- Autor: @dev AIOX por Story E0.S2
--
-- Iniciativa: ClickUp → Spalla Mirror 100% (One-Way Passive)
-- Refs:
--   - docs/stories/STORY-CLICKUP-MIRROR-E0.S2-migration-new-tables.md (v1)
--   - docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §2.2
--   - docs/epics/EPIC-CLICKUP-MIRROR-E0-schema-bootstrap.md
--
-- Cria 8 tabelas novas do espelho ClickUp:
--   god_folders               (PK VARCHAR(50), FK → god_spaces)
--   god_task_assignees        (PK composta task_id+member_id+role)
--   god_task_attachments      (PK UUID, FK → god_tasks/spalla_members)
--   god_task_time_entries     (PK UUID, FK → god_tasks/spalla_members)
--   god_views                 (PK VARCHAR(50), CHECK parent_type/tipo)
--   god_task_activity_log     (PK BIGSERIAL, dedup via event_id UNIQUE)
--   god_clickup_webhooks      (PK UUID, status lifecycle)
--   god_clickup_sync_state    (PK composta scope+scope_id, watermark)
--
-- + 1 ALTER em god_lists (coluna folder_id NULLABLE FK → god_folders)
-- + 11 índices (4 em god_task_activity_log; 1 partial pending em attachments;
--               1 partial outcome='error' em activity_log)
--
-- Idempotente via CREATE TABLE IF NOT EXISTS e ADD COLUMN IF NOT EXISTS.
-- Brownfield-safe: 100% aditivo, sem ALTER TYPE, sem DROP COLUMN.
-- Tabelas novas começam vazias — lock trivial, sem janela de manutenção.
--
-- AVISO I-13b (anti-confusão semântica):
--   Esta migration cria a TABELA `god_views` — espelho de Views do ClickUp
--   (filtros, agrupamentos, colunas, etc — dados externos).
--   NÃO CONFUNDIR com `sql/migrations/08-SQL-god-views-v2.sql` que cria
--   PostgreSQL VIEWS auxiliares (`vw_god_overview`, `vw_god_timeline`,
--   `vw_god_tarefas`, `vw_god_cohort`, `vw_god_calls`, `vw_god_pendencias`,
--   `vw_god_direcionamentos`, `vw_god_vendas`, `vw_god_contexto_ia`).
--   Semânticas completamente distintas: `god_views` é TABELA com dados
--   ClickUp; `vw_god_*` são VIEWS SQL agregadoras sobre god_tasks.
--
-- Decisões arquiteturais (ver story §Dev Notes):
--   - god_task_activity_log.task_id SEM ON DELETE (NO ACTION default):
--     audit log preserva referência mesmo se task for deletada (órfão intencional).
--   - god_task_assignees/attachments/time_entries têm ON DELETE CASCADE em task_id:
--     delete de task apaga assignees/attachments/time_entries (intencional —
--     sem task pai, esses registros perdem semântica).
--   - god_task_activity_log.id = BIGSERIAL (não UUID): log alto volume,
--     sequência inteira mais eficiente (índice B-tree menor, melhor cache hit).
--   - god_clickup_sync_state PK composta (scope, scope_id): múltiplos watermarks
--     sem colisão (global+list+folder+space+bootstrap).
--   - god_views.tipo com 15 valores no CHECK (cobre toda taxonomia ClickUp v2).
--   - god_lists.folder_id NULLABLE por design: lists existentes ficam NULL
--     (semântica "folderless list" — list direto sob space). Bootstrap E0.S7
--     popula quando detectar hierarquia folder do ClickUp.
--
-- ROLLBACK: ver §Rollback da story E0.S2 (DROP TABLE em ordem reversa de FK,
--           DROP COLUMN god_lists.folder_id ANTES de DROP TABLE god_folders).
-- =============================================================================

-- ─────────────────────────────────────────────────────────────────────────────
-- 0. Pré-check brownfield — abortar se parents de FK não existirem.
--    Defesa contra rodar a migration em DB sem o schema base.
-- ─────────────────────────────────────────────────────────────────────────────
DO $$
BEGIN
  IF to_regclass('public.god_spaces') IS NULL THEN
    RAISE EXCEPTION 'E0.S2 ABORT: parent table public.god_spaces ausente — aplicar 20260323100318_clickup_model.sql primeiro';
  END IF;
  IF to_regclass('public.spalla_members') IS NULL THEN
    RAISE EXCEPTION 'E0.S2 ABORT: parent table public.spalla_members ausente — aplicar 20260323100318_clickup_model.sql primeiro';
  END IF;
  IF to_regclass('public.god_tasks') IS NULL THEN
    RAISE EXCEPTION 'E0.S2 ABORT: parent table public.god_tasks ausente — aplicar sql/migrations/07-SQL-god-tasks-schema.sql primeiro';
  END IF;
  IF to_regclass('public.god_lists') IS NULL THEN
    RAISE EXCEPTION 'E0.S2 ABORT: parent table public.god_lists ausente — aplicar 20260323100318_clickup_model.sql primeiro';
  END IF;
END $$;

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. god_folders — DEVE vir ANTES do ALTER em god_lists.folder_id (FK parent)
--    Hierarquia ClickUp: Space → Folder → List → Task
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. ALTER god_lists.folder_id — depende de god_folders existir (passo 1).
--    Nullable por design: lists existentes ficam NULL (folderless).
-- ─────────────────────────────────────────────────────────────────────────────
ALTER TABLE public.god_lists
  ADD COLUMN IF NOT EXISTS folder_id VARCHAR(50) REFERENCES public.god_folders(id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. god_task_assignees — M:N task↔member (substitui responsavel TEXT em E0.S4)
--    PK composta (task_id, member_id, role) — sem coluna id UUID.
--    Upsert via ON CONFLICT (task_id, member_id, role) DO UPDATE.
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_task_assignees (
  task_id     UUID NOT NULL REFERENCES public.god_tasks(id) ON DELETE CASCADE,
  member_id   VARCHAR(50) NOT NULL REFERENCES public.spalla_members(id),
  role        TEXT NOT NULL DEFAULT 'assignee'
              CHECK (role IN ('assignee','watcher')),
  assigned_at TIMESTAMPTZ DEFAULT NOW(),
  PRIMARY KEY (task_id, member_id, role)
);
CREATE INDEX IF NOT EXISTS idx_god_task_assignees_member ON public.god_task_assignees (member_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 4. god_task_attachments — anexos com queue de download assíncrono.
--    CASCADE em task_id: delete de task apaga anexos vinculados.
--    Índice parcial em download_status='pending' acelera worker de download.
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 5. god_task_time_entries — time tracking ClickUp.
--    CASCADE em task_id; member_id NULLABLE (entries sem owner permitidas).
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 6. god_views — espelho de Views do ClickUp (TABELA, não PostgreSQL VIEW).
--    Ver AVISO I-13b no cabeçalho — distinto de `vw_god_*`.
--    parent_type ∈ {space,folder,list}; tipo ∈ 15 valores (taxonomia ClickUp v2).
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 7. god_task_activity_log — audit raw + dedup webhook + replay.
--    PK BIGSERIAL (não UUID) — volume alto, sequência mais eficiente.
--    task_id SEM ON DELETE (NO ACTION): logs órfãos preservam audit trail
--    mesmo após task deletada.
--    event_id UNIQUE é a chave de dedup do webhook handler.
--    4 índices: 2 simples + 1 desc (received_at) + 1 partial (outcome='error').
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 8. god_clickup_webhooks — registry de webhooks ClickUp ativos + health.
--    secret_hash: hash do secret HMAC usado pra verificar X-Signature.
--    status: active → degraded (fails) → failing → retired.
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 9. god_clickup_sync_state — watermark do reconciler + progress do bootstrap.
--    PK composta (scope, scope_id) permite múltiplos cursores sem colisão:
--      ('global','allin')        — cursor global do reconciler
--      ('list','list-abc123')    — cursor de uma list específica
--      ('bootstrap','allin')     — progresso do bootstrap E0.S7
-- ─────────────────────────────────────────────────────────────────────────────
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

-- =============================================================================
-- Pós-aplicação (rodar manualmente após esta migration):
--   NOTIFY pgrst, 'reload schema';
-- Necessário para que o PostgREST/Supabase REST API enxergue as 8 tabelas novas
-- sem reiniciar a API. Ver AC10 da story E0.S2.
-- Se NOTIFY não pegar (PGRST204 nas requests), restart manual via Supabase
-- Dashboard → Settings → API → Restart API.
-- =============================================================================
