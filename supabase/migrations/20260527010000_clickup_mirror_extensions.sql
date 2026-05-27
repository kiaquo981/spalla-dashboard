-- =============================================================================
-- Migration: ClickUp Mirror — Extensions (Story E0.S1, Migration 1/5)
-- Data: 2026-05-27
-- Autor: @dev AIOX (Heitor/James) por Story E0.S1
--
-- Iniciativa: ClickUp → Spalla Mirror 100% (One-Way Passive)
-- Refs:
--   - docs/stories/STORY-CLICKUP-MIRROR-E0.S1-migration-extensions.md (v1.1)
--   - docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §2.1
--   - docs/epics/EPIC-CLICKUP-MIRROR-E0-schema-bootstrap.md
--
-- Adiciona colunas ClickUp em 6 tabelas existentes:
--   god_tasks            (12 colunas + 3 índices)
--   god_task_subtasks    (2 colunas novas; clickup_id já existe — ver Q-1)
--                        + 1 índice UNIQUE (substitui o antigo não-UNIQUE)
--   god_task_checklist   (3 colunas + 1 índice UNIQUE)
--   god_task_comments    (8 colunas + 1 UNIQUE + 1 índice)
--   god_task_dependencies (2 colunas; CHECK em dep_type — ver Q-2)
--   god_task_tags        (2 colunas)
--
-- Idempotente via ADD COLUMN IF NOT EXISTS + CREATE [UNIQUE] INDEX IF NOT EXISTS.
-- Brownfield-safe: 100% aditivo, sem ALTER TYPE, sem DROP COLUMN.
--
-- NOTA Q-1: god_task_subtasks.clickup_id MANTÉM tipo `text` (pré-existente em
--           20260323210000). SPEC §2.1 lista VARCHAR(50). Divergência cosmética
--           — operacionalmente equivalente; SPEC pode ser atualizado retro.
--           O índice antigo idx_subtasks_clickup_id (não-UNIQUE) é dropado
--           antes de criar idx_god_task_subtasks_clickup_id (UNIQUE parcial).
--
-- NOTA Q-2: god_task_dependencies passa a ter 2 colunas de tipo:
--           - `tipo` (legacy Gantt, NOT NULL DEFAULT 'finish_to_start')
--           - `dep_type` (ClickUp espelho, nullable, CHECK em blocking/waiting_on)
--           Coexistência intencional — semânticas ortogonais.
--
-- ROLLBACK: ver §Rollback da story E0.S1 (DROP COLUMN IF EXISTS em cascata).
-- =============================================================================

-- ─────────────────────────────────────────────────────────────────────────────
-- 0. Pré-check de integridade — abortar se duplicatas em subtasks.clickup_id
--    impediriam a criação do índice UNIQUE.
-- ─────────────────────────────────────────────────────────────────────────────
DO $$
DECLARE
  v_dups INT;
BEGIN
  SELECT COUNT(*) INTO v_dups
  FROM (
    SELECT clickup_id
    FROM public.god_task_subtasks
    WHERE clickup_id IS NOT NULL
    GROUP BY clickup_id
    HAVING COUNT(*) > 1
  ) AS dup;

  IF v_dups > 0 THEN
    RAISE EXCEPTION 'E0.S1 ABORT: % clickup_id duplicado(s) em god_task_subtasks — UNIQUE index falharia. Investigar manualmente antes de re-aplicar.', v_dups;
  END IF;
END $$;

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. god_tasks — 12 colunas + 3 índices
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. god_task_subtasks — 2 colunas novas + UNIQUE index substituindo o antigo
-- ─────────────────────────────────────────────────────────────────────────────
-- Q-1: clickup_id JÁ EXISTE como `text` desde 20260323210000.
-- ADD COLUMN IF NOT EXISTS clickup_id é no-op silencioso aqui (correto por design).
-- Mantemos `text` pré-existente em vez de ALTER TYPE pra evitar lock.
ALTER TABLE public.god_task_subtasks
  ADD COLUMN IF NOT EXISTS clickup_id          VARCHAR(50),    -- no-op: já existe como text
  ADD COLUMN IF NOT EXISTS clickup_synced_at   TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS clickup_status      TEXT;

-- Q-1: dropar índice antigo não-UNIQUE antes de recriar UNIQUE
DROP INDEX IF EXISTS public.idx_subtasks_clickup_id;

CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_subtasks_clickup_id
  ON public.god_task_subtasks (clickup_id) WHERE clickup_id IS NOT NULL;

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. god_task_checklist — 3 colunas + 1 UNIQUE index
-- ─────────────────────────────────────────────────────────────────────────────
ALTER TABLE public.god_task_checklist
  ADD COLUMN IF NOT EXISTS clickup_id                  VARCHAR(50),
  ADD COLUMN IF NOT EXISTS clickup_checklist_group_id  VARCHAR(50),
  ADD COLUMN IF NOT EXISTS assignee_id                 VARCHAR(50);

CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_checklist_clickup_id
  ON public.god_task_checklist (clickup_id) WHERE clickup_id IS NOT NULL;

-- ─────────────────────────────────────────────────────────────────────────────
-- 4. god_task_comments — 8 colunas + 1 UNIQUE + 1 índice simples
-- ─────────────────────────────────────────────────────────────────────────────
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

-- ─────────────────────────────────────────────────────────────────────────────
-- 5. god_task_dependencies — 2 colunas (dep_type com CHECK)
-- ─────────────────────────────────────────────────────────────────────────────
-- Q-2: dep_type (ClickUp) coexiste com tipo (Gantt legacy) — não unificar.
ALTER TABLE public.god_task_dependencies
  ADD COLUMN IF NOT EXISTS clickup_dep_id VARCHAR(50),
  ADD COLUMN IF NOT EXISTS dep_type       TEXT
       CHECK (dep_type IN ('blocking','waiting_on'));

-- ─────────────────────────────────────────────────────────────────────────────
-- 6. god_task_tags — 2 colunas (sem índice adicional)
-- ─────────────────────────────────────────────────────────────────────────────
ALTER TABLE public.god_task_tags
  ADD COLUMN IF NOT EXISTS clickup_tag_name VARCHAR(100),
  ADD COLUMN IF NOT EXISTS cor              VARCHAR(20);

-- =============================================================================
-- Pós-aplicação (rodar manualmente após esta migration):
--   NOTIFY pgrst, 'reload schema';
-- Necessário para que o PostgREST/Supabase REST API enxergue as colunas novas
-- sem reiniciar a API. Ver AC7 da story E0.S1.
-- =============================================================================
