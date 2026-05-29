-- =============================================================================
-- ClickUp Mirror — Tier 2 (espelho completo)
-- =============================================================================
-- Continua o overhaul de 2026-05-29 (Tier 1 = PR #759, E0.S11 = PR #766).
-- Tier 2 adiciona 6 tabelas:
--   - god_clickup_views                  (per space/folder/list)
--   - god_clickup_task_comments          (per task)
--   - god_clickup_task_attachments       (inline em task.attachments[])
--   - god_clickup_task_checklists        (inline em task.checklists[])
--   - god_clickup_task_checklist_items   (filhas das checklists)
--   - god_clickup_task_time_entries      (per task, via /team/{id}/time_entries)
--
-- Princípios mantidos:
--   1. PK = clickup_<entity>_id varchar (sem UUID interno).
--   2. raw JSONB em toda tabela.
--   3. mirrored_at TIMESTAMPTZ DEFAULT now().
--   4. RLS: service_role escreve, authenticated lê.
--   5. FKs encadeadas preservam hierarquia ClickUp.
--   6. CREATE TABLE IF NOT EXISTS — idempotente.
--
-- Pós-aplicação: rodar `NOTIFY pgrst, 'reload schema';` no SQL Editor.
-- =============================================================================

BEGIN;

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. god_clickup_views — /space|folder|list/{id}/view
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_views (
  clickup_view_id        VARCHAR(50) PRIMARY KEY,
  name                   TEXT,
  type                   TEXT,
  parent_type            TEXT NOT NULL CHECK (parent_type IN ('space','folder','list','everything','workspace')),
  clickup_space_id       VARCHAR(50) REFERENCES public.god_clickup_spaces(clickup_space_id) ON DELETE CASCADE,
  clickup_folder_id      VARCHAR(50) REFERENCES public.god_clickup_folders(clickup_folder_id) ON DELETE CASCADE,
  clickup_list_id        VARCHAR(50) REFERENCES public.god_clickup_lists(clickup_list_id) ON DELETE CASCADE,
  creator_user_id        VARCHAR(50),
  protected              BOOLEAN,
  orderindex             NUMERIC,
  visibility             TEXT,
  raw                    JSONB,
  mirrored_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_views_space   ON public.god_clickup_views (clickup_space_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_views_folder  ON public.god_clickup_views (clickup_folder_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_views_list    ON public.god_clickup_views (clickup_list_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. god_clickup_task_comments — /task/{id}/comment
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_task_comments (
  clickup_comment_id     VARCHAR(50) PRIMARY KEY,
  clickup_task_id        VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  user_id                VARCHAR(50),
  comment_text           TEXT,
  resolved               BOOLEAN,
  assignee_user_id       VARCHAR(50),
  assigned_by_user_id    VARCHAR(50),
  reactions              JSONB,
  date_ms                BIGINT,
  raw                    JSONB,
  mirrored_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_comments_task ON public.god_clickup_task_comments (clickup_task_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_comments_user ON public.god_clickup_task_comments (user_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_comments_date ON public.god_clickup_task_comments (date_ms DESC);

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. god_clickup_task_attachments — inline em task.attachments[]
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_task_attachments (
  clickup_attachment_id  VARCHAR(80) PRIMARY KEY,
  clickup_task_id        VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  title                  TEXT,
  extension              TEXT,
  thumbnail_small        TEXT,
  thumbnail_medium       TEXT,
  thumbnail_large        TEXT,
  url                    TEXT,
  url_w_query            TEXT,
  uploaded_by_user_id    VARCHAR(50),
  size                   BIGINT,
  mimetype               TEXT,
  date_ms                BIGINT,
  is_folder              BOOLEAN,
  parent_comment_id      VARCHAR(50),
  raw                    JSONB,
  mirrored_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_attachments_task
  ON public.god_clickup_task_attachments (clickup_task_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 4. god_clickup_task_checklists — inline em task.checklists[]
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_task_checklists (
  clickup_checklist_id   VARCHAR(50) PRIMARY KEY,
  clickup_task_id        VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  name                   TEXT,
  orderindex             NUMERIC,
  creator_user_id        VARCHAR(50),
  resolved_count         INTEGER,
  unresolved_count       INTEGER,
  date_created_ms        BIGINT,
  raw                    JSONB,
  mirrored_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_checklists_task
  ON public.god_clickup_task_checklists (clickup_task_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 5. god_clickup_task_checklist_items — items[] das checklists
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_task_checklist_items (
  clickup_checklist_item_id  VARCHAR(50) PRIMARY KEY,
  clickup_checklist_id       VARCHAR(50) NOT NULL REFERENCES public.god_clickup_task_checklists(clickup_checklist_id) ON DELETE CASCADE,
  clickup_task_id            VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  name                       TEXT,
  orderindex                 NUMERIC,
  assignee_user_id           VARCHAR(50),
  resolved                   BOOLEAN,
  parent_item_id             VARCHAR(50),
  date_created_ms            BIGINT,
  raw                        JSONB,
  mirrored_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_checklist_items_checklist
  ON public.god_clickup_task_checklist_items (clickup_checklist_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_checklist_items_task
  ON public.god_clickup_task_checklist_items (clickup_task_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 6. god_clickup_task_time_entries — /team/{id}/time_entries
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_task_time_entries (
  clickup_time_entry_id  VARCHAR(50) PRIMARY KEY,
  clickup_task_id        VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  user_id                VARCHAR(50),
  billable               BOOLEAN,
  start_ms               BIGINT,
  end_ms                 BIGINT,
  duration_ms            BIGINT,
  description            TEXT,
  source                 TEXT,
  at_ms                  BIGINT,
  tags                   JSONB,
  raw                    JSONB,
  mirrored_at            TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_time_entries_task ON public.god_clickup_task_time_entries (clickup_task_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_time_entries_user ON public.god_clickup_task_time_entries (user_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_time_entries_start ON public.god_clickup_task_time_entries (start_ms DESC);

-- =============================================================================
-- RLS — service_role escreve, authenticated lê (mesmo padrão Tier 1)
-- =============================================================================

ALTER TABLE public.god_clickup_views                  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_comments          ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_attachments       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_checklists        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_checklist_items   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_time_entries      ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
  t TEXT;
BEGIN
  FOR t IN SELECT unnest(ARRAY[
    'god_clickup_views',
    'god_clickup_task_comments',
    'god_clickup_task_attachments',
    'god_clickup_task_checklists',
    'god_clickup_task_checklist_items',
    'god_clickup_task_time_entries'
  ])
  LOOP
    EXECUTE format($f$
      DROP POLICY IF EXISTS "%I_select_authenticated" ON public.%I;
      CREATE POLICY "%I_select_authenticated"
        ON public.%I FOR SELECT
        USING (auth.role() = ANY (ARRAY['authenticated','service_role']));

      DROP POLICY IF EXISTS "%I_write_service_role" ON public.%I;
      CREATE POLICY "%I_write_service_role"
        ON public.%I FOR ALL
        USING      (auth.role() = 'service_role')
        WITH CHECK (auth.role() = 'service_role');
    $f$, t, t, t, t, t, t, t, t);
  END LOOP;
END
$$;

COMMIT;

-- Pós-aplicação manual: NOTIFY pgrst, 'reload schema';
