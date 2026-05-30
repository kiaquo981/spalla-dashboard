-- ClickUp Mirror — Docs (aba Docs do explorer)
--
-- Espelha os documentos do workspace ClickUp (API v3) em 2 tabelas:
--   - god_clickup_docs        (1 row por doc; parent = space/folder/list)
--   - god_clickup_doc_pages   (1 row por pagina; arvore via parent_page_id)
--
-- Docs vivem na API v3 (base diferente da v2 usada pelas outras god_clickup_*),
-- por isso o ingestor usa metodos v3 dedicados em clickup_client.py.
-- READ-ONLY pro frontend (RLS authenticated/service_role, igual tier1/2/3).
-- O frontend le direto via PostgREST (_supabase.from), sem rota de backend.
--
-- Idempotente: CREATE TABLE IF NOT EXISTS. Backfill via scripts/clickup_docs_backfill.py.

BEGIN;

-- 1. god_clickup_docs — lista de /workspaces/{ws}/docs
CREATE TABLE IF NOT EXISTS public.god_clickup_docs (
  clickup_doc_id    VARCHAR(50) PRIMARY KEY,
  workspace_id      BIGINT,
  name              TEXT,
  parent_id         VARCHAR(50),            -- id do container (space/folder/list)
  parent_type       INTEGER,                -- enum ClickUp: 4=space, 5=folder, 6=list, 7=all, 12=workspace
  creator_user_id   BIGINT,                 -- clickup_user_id (resolve via god_clickup_members)
  public            BOOLEAN DEFAULT FALSE,
  doc_type          INTEGER,                -- campo `type` do doc
  deleted           BOOLEAN DEFAULT FALSE,
  date_created      TIMESTAMPTZ,
  date_updated      TIMESTAMPTZ,
  page_count        INTEGER DEFAULT 0,
  raw               JSONB,
  mirrored_at       TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_god_clickup_docs_parent
  ON public.god_clickup_docs (parent_id);

-- 2. god_clickup_doc_pages — /workspaces/{ws}/docs/{doc}/pages (content_format=text/md)
CREATE TABLE IF NOT EXISTS public.god_clickup_doc_pages (
  clickup_page_id   VARCHAR(50) PRIMARY KEY,
  clickup_doc_id    VARCHAR(50) NOT NULL REFERENCES public.god_clickup_docs(clickup_doc_id) ON DELETE CASCADE,
  parent_page_id    VARCHAR(50),            -- null = pagina raiz; senao aninhada
  workspace_id      BIGINT,
  name              TEXT,
  content           TEXT,                   -- markdown (content_format=text/md)
  creator_user_id   BIGINT,                 -- campo `creator_id`
  edited_by         BIGINT,
  deleted           BOOLEAN DEFAULT FALSE,
  archived          BOOLEAN DEFAULT FALSE,
  protected         BOOLEAN DEFAULT FALSE,
  orderindex        NUMERIC,                -- order_index v3 (int) — NUMERIC pra ordenar certo
  date_created      TIMESTAMPTZ,
  date_updated      TIMESTAMPTZ,
  date_edited       TIMESTAMPTZ,
  raw               JSONB,
  mirrored_at       TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_god_clickup_doc_pages_doc
  ON public.god_clickup_doc_pages (clickup_doc_id);

CREATE INDEX IF NOT EXISTS idx_god_clickup_doc_pages_parent
  ON public.god_clickup_doc_pages (parent_page_id);

-- 3. RLS — SELECT pra authenticated/service_role, write so service_role (igual tier1)
ALTER TABLE public.god_clickup_docs       ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.god_clickup_doc_pages  ENABLE ROW LEVEL SECURITY;

DO $$
DECLARE
  t TEXT;
BEGIN
  FOR t IN SELECT unnest(ARRAY[
    'god_clickup_docs',
    'god_clickup_doc_pages'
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
