-- Migration 3/5 — Story E0.S3: RLS em tabelas novas do ClickUp Mirror
-- Iniciativa: ClickUp → Spalla Mirror 100% (One-Way Passive)
-- Ref: docs/epics/EPIC-CLICKUP-MIRROR-E0-schema-bootstrap.md §6 E0.S3
-- Ref: docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §2.3
-- Story: docs/stories/STORY-CLICKUP-MIRROR-E0.S3-migration-rls.md
-- Gate QA: docs/gates/QA-GATE-CLICKUP-MIRROR-E0.S3-2026-05-26.md (PASS)
-- Autor: aiox-dev / 2026-05-27
--
-- 8 tabelas: god_folders, god_views, god_task_assignees, god_task_attachments,
--            god_task_time_entries, god_task_activity_log,
--            god_clickup_webhooks, god_clickup_sync_state
--
-- Policies: leitura para authenticated (SELECT), escrita só para service_role (ALL).
-- Padrão: auth.role() — mesmo padrão de 20260323100318_clickup_model.sql linhas 196-228.
-- Endurecimento intencional vs padrão histórico: write=service_role (não authenticated),
-- pois o mirror é one-way passivo — backend Python é o único writer legítimo.
--
-- NOTA: god_task_activity_log usa BIGSERIAL (id) → GRANT USAGE ON SEQUENCE é obrigatório
--       senão INSERT falha mesmo via service_role (Postgres exige USAGE na sequence).
--       Esta foi a lição cruzada absorvida do gate QA da E0.S2.
--
-- ROLLBACK: ver §Rollback no arquivo da story (DROP POLICY + DISABLE RLS + REVOKE).
-- DEPENDE DE: E0.S1 (PR #714) e E0.S2 (PR #715) aplicadas em prod.
--             Pré-check DO block abaixo aborta com EXCEPTION clara caso E0.S2 não tenha rodado.

-- ============================================================
-- Pré-check: confirmar que as 8 tabelas existem (vieram da migration E0.S2)
-- ============================================================
DO $$
DECLARE t TEXT;
BEGIN
  FOR t IN SELECT unnest(ARRAY[
    'god_folders','god_views','god_task_assignees','god_task_attachments',
    'god_task_time_entries','god_task_activity_log',
    'god_clickup_webhooks','god_clickup_sync_state']) LOOP
    IF to_regclass(format('public.%I', t)) IS NULL THEN
      RAISE EXCEPTION 'Table public.% missing — apply E0.S2 migration first', t;
    END IF;
  END LOOP;
END $$;

-- ============================================================
-- ENABLE RLS + 2 policies por tabela (loop para evitar repetição)
-- Padrão por tabela:
--   - "{tabela}: read"  → FOR SELECT USING (auth.role() = 'authenticated')
--   - "{tabela}: write" → FOR ALL    USING (auth.role() = 'service_role')
--                                    WITH CHECK (auth.role() = 'service_role')
-- DROP POLICY IF EXISTS antes do CREATE garante idempotência (AC10).
-- ============================================================
DO $$ DECLARE t TEXT;
BEGIN
  FOR t IN SELECT unnest(ARRAY[
    'god_folders','god_views','god_task_assignees','god_task_attachments',
    'god_task_time_entries','god_task_activity_log',
    'god_clickup_webhooks','god_clickup_sync_state']) LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format($p$DROP POLICY IF EXISTS "%1$s: read" ON public.%1$I$p$, t);
    EXECUTE format($p$CREATE POLICY "%1$s: read" ON public.%1$I FOR SELECT USING (auth.role() = 'authenticated')$p$, t);
    EXECUTE format($p$DROP POLICY IF EXISTS "%1$s: write" ON public.%1$I$p$, t);
    EXECUTE format($p$CREATE POLICY "%1$s: write" ON public.%1$I FOR ALL USING (auth.role() = 'service_role') WITH CHECK (auth.role() = 'service_role')$p$, t);
  END LOOP;
END $$;

-- ============================================================
-- GRANT USAGE ON SEQUENCE para god_task_activity_log (BIGSERIAL)
-- Necessário para que INSERT via service_role gere o id automático.
-- Sem este GRANT, INSERT falha com:
--   "permission denied for sequence god_task_activity_log_id_seq"
-- mesmo que a policy RLS permita a escrita.
--
-- Inclusão de 'authenticated' é defensiva (espelha padrão histórico); a write
-- policy ainda bloqueia o INSERT em si, então é dead-grant intencional.
-- Das 8 tabelas, só god_task_activity_log usa BIGSERIAL — as outras 7 são
-- UUID/TEXT/composite-PK, sem sequence associada.
-- ============================================================
GRANT USAGE, SELECT ON SEQUENCE public.god_task_activity_log_id_seq TO authenticated, service_role;
