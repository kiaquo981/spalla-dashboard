-- =============================================================================
-- ClickUp Mirror — Tier 1 (MVP do espelho real)
-- =============================================================================
-- Decisão estratégica 2026-05-29 (Kaique): Spalla deve ser ESPELHO 1:1 do que
-- acontece no ClickUp. As tabelas god_* legacy do Spalla (workflow nativo:
-- sprints, mentorados, recorrências) ficam INTACTAS. As novas god_clickup_*
-- abaixo recebem o mirror puro, schema en-US fiel à API ClickUp v2.
--
-- Princípios:
--   1. PK = clickup_<entity>_id varchar (sem UUID interno) — mirror puro.
--   2. raw JSONB em toda tabela — payload original da API, defesa contra drift.
--   3. mirrored_at TIMESTAMPTZ DEFAULT now() — última vez que o Spalla viu.
--   4. RLS: service_role escreve, authenticated lê.
--   5. FKs encadeadas preservam hierarquia ClickUp.
--   6. Idempotente: CREATE TABLE IF NOT EXISTS.
--
-- Pós-aplicação: rodar `NOTIFY pgrst, 'reload schema';` no SQL Editor pra que
-- PostgREST/Supabase REST API enxergue as tabelas novas sem restart manual.
-- =============================================================================

BEGIN;

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. god_clickup_members — workspace members (/team/{id} → members[].user)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_members (
  clickup_user_id      VARCHAR(50) PRIMARY KEY,
  username             TEXT,
  email                TEXT,
  color                TEXT,
  profile_picture      TEXT,
  initials             TEXT,
  role                 INTEGER,
  role_key             TEXT,
  role_subtype         INTEGER,
  custom_role_id       INTEGER,
  last_active_ms       BIGINT,
  date_joined_ms       BIGINT,
  date_invited_ms      BIGINT,
  raw                  JSONB,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_members_email
  ON public.god_clickup_members (email);

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. god_clickup_spaces — top-level (/team/{id}/space)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_spaces (
  clickup_space_id     VARCHAR(50) PRIMARY KEY,
  name                 TEXT,
  color                TEXT,
  avatar               TEXT,
  private              BOOLEAN,
  archived             BOOLEAN,
  multiple_assignees   BOOLEAN,
  admin_can_manage     BOOLEAN,
  features             JSONB,
  raw                  JSONB,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. god_clickup_statuses — statuses POR SPACE (sem isso task.status_id flutua)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_statuses (
  clickup_status_id    VARCHAR(50) NOT NULL,
  clickup_space_id     VARCHAR(50) NOT NULL REFERENCES public.god_clickup_spaces(clickup_space_id) ON DELETE CASCADE,
  status               TEXT NOT NULL,
  type                 TEXT,
  color                TEXT,
  orderindex           INTEGER,
  raw                  JSONB,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (clickup_space_id, clickup_status_id)
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 4. god_clickup_custom_items — task types do workspace (Call/Dossier/etc)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_custom_items (
  clickup_custom_item_id  INTEGER PRIMARY KEY,
  name                    TEXT NOT NULL,
  description             TEXT,
  avatar                  JSONB,
  raw                     JSONB,
  mirrored_at             TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 5. god_clickup_folders — /space/{id}/folder
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_folders (
  clickup_folder_id    VARCHAR(50) PRIMARY KEY,
  clickup_space_id     VARCHAR(50) NOT NULL REFERENCES public.god_clickup_spaces(clickup_space_id) ON DELETE CASCADE,
  name                 TEXT NOT NULL,
  orderindex           INTEGER,
  override_statuses    BOOLEAN,
  hidden               BOOLEAN,
  archived             BOOLEAN,
  task_count           INTEGER,
  raw                  JSONB,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_folders_space
  ON public.god_clickup_folders (clickup_space_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 6. god_clickup_lists — /folder/{id}/list OR /space/{id}/list (folderless)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_lists (
  clickup_list_id      VARCHAR(50) PRIMARY KEY,
  clickup_space_id     VARCHAR(50) NOT NULL REFERENCES public.god_clickup_spaces(clickup_space_id) ON DELETE CASCADE,
  clickup_folder_id    VARCHAR(50) REFERENCES public.god_clickup_folders(clickup_folder_id) ON DELETE SET NULL,
  name                 TEXT NOT NULL,
  content              TEXT,
  orderindex           INTEGER,
  archived             BOOLEAN,
  override_statuses    BOOLEAN,
  task_count           INTEGER,
  due_date_ms          BIGINT,
  start_date_ms        BIGINT,
  assignee_user_id     VARCHAR(50),
  raw                  JSONB,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_lists_space  ON public.god_clickup_lists (clickup_space_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_lists_folder ON public.god_clickup_lists (clickup_folder_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 7. god_clickup_tasks — /list/{id}/task (heart of the mirror)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_tasks (
  clickup_task_id          VARCHAR(50) PRIMARY KEY,
  clickup_list_id          VARCHAR(50) NOT NULL REFERENCES public.god_clickup_lists(clickup_list_id) ON DELETE CASCADE,
  clickup_parent_id        VARCHAR(50),
  clickup_top_level_parent VARCHAR(50),
  clickup_custom_item_id   INTEGER REFERENCES public.god_clickup_custom_items(clickup_custom_item_id) ON DELETE SET NULL,
  custom_id                TEXT,
  name                     TEXT NOT NULL,
  text_content             TEXT,
  description              TEXT,
  status                   JSONB,
  status_id                VARCHAR(50),
  priority                 JSONB,
  creator_user_id          VARCHAR(50),
  date_created_ms          BIGINT,
  date_updated_ms          BIGINT,
  date_closed_ms           BIGINT,
  date_done_ms             BIGINT,
  due_date_ms              BIGINT,
  start_date_ms            BIGINT,
  time_estimate_ms         BIGINT,
  time_spent_ms            BIGINT,
  points                   NUMERIC,
  archived                 BOOLEAN,
  url                      TEXT,
  permission_level         TEXT,
  custom_fields            JSONB,
  sharing                  JSONB,
  raw                      JSONB,
  webhook_version          INTEGER NOT NULL DEFAULT 0,
  mirrored_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_tasks_list      ON public.god_clickup_tasks (clickup_list_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_tasks_parent    ON public.god_clickup_tasks (clickup_parent_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_tasks_status    ON public.god_clickup_tasks (status_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_tasks_custom    ON public.god_clickup_tasks (clickup_custom_item_id);
CREATE INDEX IF NOT EXISTS idx_god_clickup_tasks_date_upd  ON public.god_clickup_tasks (date_updated_ms DESC);

-- ─────────────────────────────────────────────────────────────────────────────
-- 8. god_clickup_task_assignees — M:N task↔member, role-flagged
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_task_assignees (
  clickup_task_id      VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  clickup_user_id      VARCHAR(50) NOT NULL,
  role                 TEXT NOT NULL CHECK (role IN ('assignee','watcher','group_assignee')),
  raw                  JSONB,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (clickup_task_id, clickup_user_id, role)
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_assignees_user
  ON public.god_clickup_task_assignees (clickup_user_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 9. god_clickup_tags — catálogo de tags (identificadas por NOME no ClickUp)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_tags (
  name                 TEXT PRIMARY KEY,
  tag_fg_color         TEXT,
  tag_bg_color         TEXT,
  raw                  JSONB,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ─────────────────────────────────────────────────────────────────────────────
-- 10. god_clickup_task_tags — M:N task↔tag (por nome)
-- ─────────────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.god_clickup_task_tags (
  clickup_task_id      VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  tag_name             TEXT NOT NULL REFERENCES public.god_clickup_tags(name) ON DELETE CASCADE,
  mirrored_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (clickup_task_id, tag_name)
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_tags_tag
  ON public.god_clickup_task_tags (tag_name);

-- =============================================================================
-- RLS — service_role escreve, authenticated lê
-- =============================================================================

ALTER TABLE public.god_clickup_members         ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_spaces          ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_statuses        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_custom_items    ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_folders         ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_lists           ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_tasks           ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_assignees  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_tags            ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_tags       ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
  t TEXT;
BEGIN
  FOR t IN SELECT unnest(ARRAY[
    'god_clickup_members','god_clickup_spaces','god_clickup_statuses',
    'god_clickup_custom_items','god_clickup_folders','god_clickup_lists',
    'god_clickup_tasks','god_clickup_task_assignees','god_clickup_tags',
    'god_clickup_task_tags'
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
