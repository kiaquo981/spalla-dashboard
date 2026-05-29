-- =============================================================================
-- ClickUp Mirror — Tier 3 (paridade total)
-- =============================================================================
-- Fecha o overhaul iniciado em PR #759 (Tier 1), continuado em PR #766 (E0.S11)
-- e PR #767 (Tier 2). Tier 3 adiciona 3 tabelas que extraem campos que até
-- agora viviam só em `god_clickup_tasks.raw` (JSONB) — passam a ter colunas
-- explícitas pra query agregada eficiente:
--   - god_clickup_task_dependencies   (M:N task↔task, type=waiting-on/blocking)
--   - god_clickup_task_linked_tasks   (M:N task↔task, direcional)
--   - god_clickup_task_sharing        (single row por task, pk=task_id)
--
-- Princípios mantidos:
--   1. PK = clickup_<entity>_id varchar (sem UUID interno).
--   2. raw JSONB em toda tabela — payload original.
--   3. mirrored_at TIMESTAMPTZ DEFAULT now().
--   4. RLS: service_role escreve, authenticated lê.
--   5. FKs encadeadas (task↔tasks).
--   6. CREATE TABLE IF NOT EXISTS — idempotente.
--
-- Pós-aplicação: rodar `NOTIFY pgrst, 'reload schema';` no SQL Editor.
-- =============================================================================

BEGIN;

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. god_clickup_task_dependencies — inline em task.dependencies[]
-- ─────────────────────────────────────────────────────────────────────────────
-- ClickUp dependencies shape:
--   {task_id, depends_on, type, date_created, userid, workspace_id}
-- type=0 → "waiting on" (task depends on depends_on); type=1 → "blocking".
-- A relação é direcional: task A depende de B, B bloqueia A. Manter os dois
-- lados é responsabilidade do payload ClickUp (espelhamos cada lado se vier).
CREATE TABLE IF NOT EXISTS public.god_clickup_task_dependencies (
  clickup_task_id        VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  depends_on_task_id     VARCHAR(50) NOT NULL,
  dependency_type        INTEGER NOT NULL CHECK (dependency_type IN (0, 1)),
  user_id                VARCHAR(50),
  workspace_id           VARCHAR(50),
  date_created_ms        BIGINT,
  raw                    JSONB,
  mirrored_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (clickup_task_id, depends_on_task_id, dependency_type)
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_deps_depends_on
  ON public.god_clickup_task_dependencies (depends_on_task_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. god_clickup_task_linked_tasks — inline em task.linked_tasks[]
-- ─────────────────────────────────────────────────────────────────────────────
-- ClickUp linked_tasks shape:
--   {task_id, link_id, date_created, userid, workspace_id}
-- task_id é o OUTRO lado do link; preservamos como linked_to_task_id pra
-- clareza de direção. ClickUp duplica em ambos lados (A→B e B→A) — não
-- compactamos pra preservar fidelidade.
CREATE TABLE IF NOT EXISTS public.god_clickup_task_linked_tasks (
  clickup_task_id        VARCHAR(50) NOT NULL REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  linked_to_task_id      VARCHAR(50) NOT NULL,
  link_id                VARCHAR(80),
  user_id                VARCHAR(50),
  workspace_id           VARCHAR(50),
  date_created_ms        BIGINT,
  raw                    JSONB,
  mirrored_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (clickup_task_id, linked_to_task_id)
);
CREATE INDEX IF NOT EXISTS idx_god_clickup_task_linked_to
  ON public.god_clickup_task_linked_tasks (linked_to_task_id);

-- ─────────────────────────────────────────────────────────────────────────────
-- 3. god_clickup_task_sharing — inline em task.sharing (object)
-- ─────────────────────────────────────────────────────────────────────────────
-- ClickUp sharing shape:
--   {public, public_share_expires_on, public_fields, token, seo_optimized}
-- public_fields é um array de field names visíveis na public view.
CREATE TABLE IF NOT EXISTS public.god_clickup_task_sharing (
  clickup_task_id            VARCHAR(50) PRIMARY KEY REFERENCES public.god_clickup_tasks(clickup_task_id) ON DELETE CASCADE,
  public                     BOOLEAN,
  public_share_expires_on_ms BIGINT,
  public_fields              JSONB,
  token                      TEXT,
  seo_optimized              BOOLEAN,
  raw                        JSONB,
  mirrored_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- =============================================================================
-- RLS — service_role escreve, authenticated lê (mesmo padrão Tier 1+2)
-- =============================================================================

ALTER TABLE public.god_clickup_task_dependencies   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_linked_tasks   ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_task_sharing        ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
  t TEXT;
BEGIN
  FOR t IN SELECT unnest(ARRAY[
    'god_clickup_task_dependencies',
    'god_clickup_task_linked_tasks',
    'god_clickup_task_sharing'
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
