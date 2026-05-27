-- Story E0.S4 — Backfill responsavel TEXT → god_task_assignees (M:N) (Migration 4/5)
-- Iniciativa: ClickUp → Spalla Mirror 100% (One-Way Passive)
-- Ref: docs/epics/EPIC-CLICKUP-MIRROR-E0-schema-bootstrap.md §6 E0.S4
-- Ref: docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §11.2
-- Ref: docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md AC-E0.3 (cobertura ≥95%)
-- Ref: docs/gates/QA-GATE-CLICKUP-MIRROR-E0.S4-2026-05-26.md (PASS_COM_RESSALVAS)
-- Autor: Dex (AIOX Dev) / 2026-05-27
-- ROLLBACK: TRUNCATE TABLE public.god_task_assignees;
--           DROP VIEW IF EXISTS public.vw_tasks_responsavel_nao_migrado;
-- AVISO: Se E0.S6/S7 já popularam god_task_assignees, TRUNCATE perde esses dados também.
--        Este backfill deve rodar ANTES do bootstrap (E0.S7). Ver §Rollback na story.
-- Estratégia: name-match LOWER(responsavel/acompanhante) vs LOWER(nome_curto/clickup_username)
-- Idempotente: ON CONFLICT (task_id, member_id, role) DO NOTHING

-- Pré-check 1: confirmar god_task_assignees existe (E0.S2 mergeada)
DO $$
BEGIN
  IF to_regclass('public.god_task_assignees') IS NULL THEN
    RAISE EXCEPTION 'god_task_assignees missing — apply E0.S2 first';
  END IF;
END $$;

-- Pré-check 2.1 (QA NEW-1): contagem de tasks com responsavel='sistema'
-- Migration 20260408090000_normalize_responsavel fundiu 'sistema'/'equipe'/'' → 'sistema'.
-- Sem membro id='sistema' em spalla_members, todas essas viram órfãs garantidas.
-- Documentar contagem no PR body para justificar % de cobertura final.
DO $$
DECLARE
  tasks_sistema INT;
BEGIN
  SELECT count(*) INTO tasks_sistema
    FROM public.god_tasks
    WHERE responsavel = 'sistema';
  RAISE NOTICE 'PRE-CHECK 2.1: % tasks com responsavel=''sistema'' (órfãs garantidas — sem membro correspondente em spalla_members)', tasks_sistema;
END $$;

-- Métrica pré-backfill (logging)
DO $$
DECLARE
  total INT;
  com_resp INT;
BEGIN
  SELECT count(*) INTO total FROM public.god_tasks;
  SELECT count(*) INTO com_resp
    FROM public.god_tasks
    WHERE responsavel IS NOT NULL AND responsavel != '';
  RAISE NOTICE 'Backfill pré-execução: % tasks total, % com responsavel', total, com_resp;
END $$;

-- Backfill principal: responsavel TEXT → god_task_assignees (role='assignee')
-- Match: LOWER(responsavel) = LOWER(nome_curto) OU LOWER(responsavel) = LOWER(clickup_username)
INSERT INTO public.god_task_assignees (task_id, member_id, role)
SELECT t.id, m.id, 'assignee'
FROM public.god_tasks t
JOIN public.spalla_members m
  ON LOWER(t.responsavel) = LOWER(m.nome_curto)
  OR LOWER(t.responsavel) = LOWER(m.clickup_username)
WHERE t.responsavel IS NOT NULL
  AND t.responsavel != ''
ON CONFLICT (task_id, member_id, role) DO NOTHING;

-- Backfill secundário: acompanhante TEXT → god_task_assignees (segundo assignee)
-- Mesmo role='assignee'; PK composta garante que não conflita com o principal
INSERT INTO public.god_task_assignees (task_id, member_id, role)
SELECT t.id, m.id, 'assignee'
FROM public.god_tasks t
JOIN public.spalla_members m
  ON LOWER(t.acompanhante) = LOWER(m.nome_curto)
  OR LOWER(t.acompanhante) = LOWER(m.clickup_username)
WHERE t.acompanhante IS NOT NULL
  AND t.acompanhante != ''
ON CONFLICT (task_id, member_id, role) DO NOTHING;

-- Verificação de cobertura pós-backfill (AC4 + AC7)
DO $$
DECLARE
  com_resp INT;
  matched  INT;
  cobertura NUMERIC;
BEGIN
  SELECT count(*) INTO com_resp
    FROM public.god_tasks
    WHERE responsavel IS NOT NULL AND responsavel != '';

  SELECT count(DISTINCT task_id) INTO matched
    FROM public.god_task_assignees
    WHERE role = 'assignee';

  IF com_resp = 0 THEN
    RAISE NOTICE 'Backfill: zero tasks com responsavel — nada a fazer';
    RETURN;
  END IF;

  cobertura := (matched::NUMERIC / com_resp::NUMERIC) * 100;
  RAISE NOTICE 'Backfill cobertura: % de % tasks (% pct)',
    matched, com_resp, ROUND(cobertura, 2);

  IF cobertura < 80 THEN
    RAISE WARNING
      'Cobertura abaixo de 80%% (atual: %) — investigar tasks orfas antes de continuar',
      ROUND(cobertura, 2);
  END IF;
END $$;

-- View permanente para investigar tasks não migradas (debug + auditoria pós-bootstrap)
CREATE OR REPLACE VIEW public.vw_tasks_responsavel_nao_migrado AS
SELECT
  t.id,
  t.titulo,
  t.responsavel,
  t.acompanhante
FROM public.god_tasks t
LEFT JOIN public.god_task_assignees a ON a.task_id = t.id
WHERE (t.responsavel IS NOT NULL AND t.responsavel != '')
  AND a.task_id IS NULL;

COMMENT ON VIEW public.vw_tasks_responsavel_nao_migrado IS
'Tasks com responsavel TEXT preenchido mas sem entry em god_task_assignees. '
'Causas comuns: nome completo (ex: "Mariza Silva" em vez de "mariza"), '
'responsavel=''sistema'' (normalize 20260408090000 sem membro correspondente), '
'nome de membro que saiu da equipe, ou typo. Investigar manualmente. '
'Criada pela story E0.S4 — NÃO dropar; útil para auditoria pós-bootstrap.';
