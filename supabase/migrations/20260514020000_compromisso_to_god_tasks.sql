-- ─────────────────────────────────────────────────────────────────────────
-- Compromisso da equipe → Task no /tasks do Spalla
--
-- Contexto: PRD-FILTROS-PENDENCIAS-COMBINADOS-2026-05-13.md, seção
-- "CORREÇÃO 2026-05-13 (escopo F3: Spalla, não ClickUp)".
--
-- F3.1' — quando classifier do v34 marca pendencia_tipo='compromisso_equipe'
-- em interacoes_mentoria, AUTOMÁTICO cria task em god_tasks via
-- bridge_create_task() pré-existente (migration 42-SQL-task-bridge).
-- Dedup via interacao_origem_id.
--
-- F3.2' — bidirecional: quando god_tasks.status muda pra 'concluida' E
-- tem interacao_origem_id, marca a pendência original como respondida.
-- Evita loop infinito (trigger só dispara em transição OLD≠NEW e o
-- UPDATE em interacoes_mentoria não tem trigger reverso).
--
-- Reaproveita campos existentes em god_tasks:
--   - interacao_origem_id (já criado em 42-SQL-task-bridge)
--   - auto_created (idem)
--   - confianca_ia (idem; usa 1.0 pra regex match)
--
-- Reaproveita função existente:
--   - bridge_create_task() pra encapsular auto-categorização space/list
--     baseada em fase_jornada do mentorado.
-- ─────────────────────────────────────────────────────────────────────────

-- ─────────────────────────────────────────────────────────────────────────
-- 1. F3.1' — Trigger: compromisso_equipe → task automática
-- ─────────────────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION fn_create_task_from_compromisso()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
  v_task_id          UUID;
  v_responsavel      TEXT;
  v_data_fim         DATE;
  v_titulo           TEXT;
  v_descricao        TEXT;
  v_existing_task    UUID;
BEGIN
  -- Filtro de entrada: só compromisso da equipe
  IF NEW.pendencia_tipo IS DISTINCT FROM 'compromisso_equipe' THEN
    RETURN NEW;
  END IF;

  IF NEW.mentorado_id IS NULL THEN
    RETURN NEW;
  END IF;

  -- Dedup: se já existe task linkada a essa interação, no-op.
  -- Caso v34 dispare trigger 2x por algum retry.
  SELECT id INTO v_existing_task
    FROM god_tasks
   WHERE interacao_origem_id = NEW.id
   LIMIT 1;

  IF v_existing_task IS NOT NULL THEN
    RETURN NEW;
  END IF;

  -- Responsável: consultor_responsavel do mentorado (texto livre hoje:
  -- 'Lara', 'Heitor', etc). Fallback: 'Suporte CASE'.
  -- Se autor_identificado (quem escreveu o compromisso) existir, prefere
  -- ele — quem prometeu é quem cumpre.
  v_responsavel := COALESCE(
    NEW.autor_identificado,
    (SELECT consultor_responsavel FROM mentorados WHERE id = NEW.mentorado_id),
    'Suporte CASE'
  );

  -- Data: usa prazo_estimado_dias se houver, senão +3 dias default.
  v_data_fim := (NEW.created_at::date + COALESCE(NEW.prazo_estimado_dias, 3));

  -- Título: prefixo "Combinado:" + primeiros 60 chars do conteúdo.
  v_titulo := 'Combinado: ' || LEFT(REGEXP_REPLACE(NEW.conteudo, '\s+', ' ', 'g'), 60);
  IF LENGTH(NEW.conteudo) > 60 THEN
    v_titulo := v_titulo || '...';
  END IF;

  -- Descrição com link de volta pra mensagem.
  v_descricao := 'Detectado via WhatsApp em ' ||
                 to_char(NEW.created_at AT TIME ZONE 'America/Sao_Paulo', 'DD/MM HH24:MI BRT') ||
                 E'\n\n' ||
                 'Mensagem: "' || NEW.conteudo || '"' ||
                 CASE
                   WHEN NEW.prazo_estimado_dias IS NOT NULL
                   THEN E'\n\nPrazo extraído: ' || NEW.prazo_estimado_dias::text || ' dia(s)'
                   ELSE E'\n\nSem prazo explícito — default +3 dias'
                 END;

  -- Cria task via bridge (auto-categoriza space/list).
  v_task_id := bridge_create_task(
    p_mentorado_id  => NEW.mentorado_id,
    p_titulo        => v_titulo,
    p_descricao     => v_descricao,
    p_responsavel   => v_responsavel,
    p_prioridade    => 'normal',
    p_data_fim      => v_data_fim,
    p_fonte         => 'compromisso_auto',
    p_interacao_id  => NEW.id,
    p_confianca     => 1.0,  -- regex match é determinístico
    p_tags          => ARRAY['combinado', 'auto']
  );

  RETURN NEW;
EXCEPTION WHEN OTHERS THEN
  -- Não bloquear o INSERT principal se a criação da task falhar.
  -- Loga via raise notice (visível em logs do Supabase).
  RAISE WARNING 'fn_create_task_from_compromisso falhou pra interacao %: %', NEW.id, SQLERRM;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_create_task_from_compromisso ON interacoes_mentoria;
CREATE TRIGGER trg_create_task_from_compromisso
  AFTER INSERT ON interacoes_mentoria
  FOR EACH ROW
  WHEN (NEW.pendencia_tipo = 'compromisso_equipe')
  EXECUTE FUNCTION fn_create_task_from_compromisso();


-- ─────────────────────────────────────────────────────────────────────────
-- 2. F3.2' — Trigger: task concluída → marca pendência respondida
-- ─────────────────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION fn_propagate_task_resolution()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
  -- Só dispara em transição pra 'concluida' (não em insert nem em outras transições).
  IF OLD.status IS NOT DISTINCT FROM NEW.status THEN
    RETURN NEW;
  END IF;

  IF NEW.status <> 'concluida' THEN
    RETURN NEW;
  END IF;

  IF NEW.interacao_origem_id IS NULL THEN
    RETURN NEW;
  END IF;

  -- Marca a interação original como respondida. Já existe trigger
  -- sync_respondido_with_status_pendencia (migration 20260507120000) que
  -- mantém respondido=true ↔ status_pendencia='atendida' alinhados.
  UPDATE interacoes_mentoria
     SET respondido       = true,
         respondido_em    = COALESCE(respondido_em, NOW()),
         status_pendencia = 'atendida',
         updated_at       = NOW()
   WHERE id = NEW.interacao_origem_id
     AND COALESCE(respondido, false) = false;

  RETURN NEW;
EXCEPTION WHEN OTHERS THEN
  RAISE WARNING 'fn_propagate_task_resolution falhou pra task %: %', NEW.id, SQLERRM;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_propagate_task_resolution ON god_tasks;
CREATE TRIGGER trg_propagate_task_resolution
  AFTER UPDATE OF status ON god_tasks
  FOR EACH ROW
  WHEN (NEW.status = 'concluida' AND NEW.interacao_origem_id IS NOT NULL)
  EXECUTE FUNCTION fn_propagate_task_resolution();


-- ─────────────────────────────────────────────────────────────────────────
-- 3. Backfill 1-shot: criar tasks pros compromissos retroativos.
--    Idempotente: só processa compromissos sem task linkada.
--
-- USO (manual, após confirmar que F3.1 trigger está funcionando):
--   SELECT * FROM backfill_tasks_from_compromissos();
-- ─────────────────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION backfill_tasks_from_compromissos()
RETURNS TABLE (
  total_processadas   bigint,
  tasks_criadas       bigint,
  ja_existentes       bigint,
  sem_mentorado       bigint
)
LANGUAGE plpgsql
AS $$
DECLARE
  r RECORD;
  v_criadas     bigint := 0;
  v_existentes  bigint := 0;
  v_sem_mentor  bigint := 0;
  v_task_id     UUID;
BEGIN
  FOR r IN
    SELECT i.* FROM interacoes_mentoria i
     WHERE i.pendencia_tipo = 'compromisso_equipe'
       AND i.created_at >= NOW() - INTERVAL '30 days'
  LOOP
    IF r.mentorado_id IS NULL THEN
      v_sem_mentor := v_sem_mentor + 1;
      CONTINUE;
    END IF;

    -- Check dedup
    IF EXISTS (SELECT 1 FROM god_tasks WHERE interacao_origem_id = r.id) THEN
      v_existentes := v_existentes + 1;
      CONTINUE;
    END IF;

    -- Cria via mesma lógica do trigger (chama a função do trigger
    -- manualmente passando r como NEW)
    BEGIN
      v_task_id := bridge_create_task(
        p_mentorado_id => r.mentorado_id,
        p_titulo       => 'Combinado: ' || LEFT(REGEXP_REPLACE(r.conteudo, '\s+', ' ', 'g'), 60) ||
                          CASE WHEN LENGTH(r.conteudo) > 60 THEN '...' ELSE '' END,
        p_descricao    => 'Detectado via WhatsApp em ' ||
                          to_char(r.created_at AT TIME ZONE 'America/Sao_Paulo', 'DD/MM HH24:MI BRT') ||
                          E'\n\nMensagem: "' || r.conteudo || '"',
        p_responsavel  => COALESCE(
                            r.autor_identificado,
                            (SELECT consultor_responsavel FROM mentorados WHERE id = r.mentorado_id),
                            'Suporte CASE'
                          ),
        p_prioridade   => 'normal',
        p_data_fim     => (r.created_at::date + COALESCE(r.prazo_estimado_dias, 3)),
        p_fonte        => 'compromisso_auto_backfill',
        p_interacao_id => r.id,
        p_confianca    => 1.0,
        p_tags         => ARRAY['combinado', 'auto', 'backfill']
      );
      v_criadas := v_criadas + 1;
    EXCEPTION WHEN OTHERS THEN
      RAISE WARNING 'backfill_tasks falhou pra interacao %: %', r.id, SQLERRM;
    END;
  END LOOP;

  RETURN QUERY SELECT
    (v_criadas + v_existentes + v_sem_mentor)::bigint AS total_processadas,
    v_criadas::bigint                                  AS tasks_criadas,
    v_existentes::bigint                               AS ja_existentes,
    v_sem_mentor::bigint                               AS sem_mentorado;
END;
$$;

COMMENT ON FUNCTION backfill_tasks_from_compromissos() IS
  'Cria tasks god_tasks pros compromissos_equipe dos últimos 30 dias que ainda não têm task linkada. Idempotente (dedup via interacao_origem_id). Rodar APÓS aplicar fix do backfill SQL (20260514010000) que captura os compromissos retroativos primeiro.';
