-- ============================================================
-- Migration: ClickUp Mirror — UNIQUE em god_task_tags.clickup_tag_name
-- Data: 2026-05-27
-- Autor: @dev AIOX (orquestrado por Orion)
--
-- Pré-requisito da Story E0.S6 (apply_task_snapshot) — descoberto
-- via gate QA round 2 (I-S6-V2-01).
--
-- Por quê:
--   ClickUp NÃO dá ID estável de tag — só nome. O catálogo
--   god_task_tags é chaveado por clickup_tag_name. Sem UNIQUE,
--   apply_task_snapshot vai criar duplicatas no catálogo a cada
--   webhook taskTagUpdated.
--
-- Aplicar APÓS migration 20260527010000 (E0.S1) que adicionou
-- a coluna clickup_tag_name em god_task_tags.
-- ============================================================

-- Pré-check: confirmar que a coluna existe (vieram da PR #714)
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = 'public'
      AND table_name = 'god_task_tags'
      AND column_name = 'clickup_tag_name'
  ) THEN
    RAISE EXCEPTION 'god_task_tags.clickup_tag_name missing — apply E0.S1 (PR #714) first';
  END IF;
END $$;

-- Pré-check: detectar duplicatas existentes que impediriam o UNIQUE
DO $$
DECLARE
  dup_count INT;
BEGIN
  SELECT count(*) INTO dup_count
  FROM (
    SELECT clickup_tag_name, count(*) AS c
    FROM public.god_task_tags
    WHERE clickup_tag_name IS NOT NULL
    GROUP BY clickup_tag_name
    HAVING count(*) > 1
  ) AS dup;
  IF dup_count > 0 THEN
    RAISE EXCEPTION 'Duplicatas em god_task_tags.clickup_tag_name detectadas (% nomes). Limpar antes de criar UNIQUE.', dup_count;
  END IF;
END $$;

-- Criar UNIQUE INDEX parcial
CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_tags_clickup_tag_name
  ON public.god_task_tags (clickup_tag_name)
  WHERE clickup_tag_name IS NOT NULL;
