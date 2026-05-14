-- ─────────────────────────────────────────────────────────────────────────
-- Fix: god_tasks.interacao_origem_id é UUID, interacoes_mentoria.id é
-- BIGINT. Migration 20260514020000 assumiu compatibilidade e quebra com
-- "operator does not exist: uuid = bigint".
--
-- Solução conservadora: adicionar coluna nova interacao_mentoria_id BIGINT
-- (a UUID antiga fica intacta pra não quebrar quem já usa). Reescrever
-- trigger forward, trigger reverso e backfill_tasks pra usar a nova.
--
-- Equivalente ao que foi aplicado em prod via SQL Editor em 14/05 ~01h
-- (arquivo 20260514-040000-FIX-uuid-bigint-mismatch.sql em
-- ~/Downloads/comandos-pra-rodar/). Este arquivo formaliza a mudança no
-- repo pra próximo deploy ficar consistente.
-- ─────────────────────────────────────────────────────────────────────────

-- 1. Coluna nova com tipo certo
ALTER TABLE god_tasks ADD COLUMN IF NOT EXISTS interacao_mentoria_id BIGINT;
CREATE INDEX IF NOT EXISTS idx_god_tasks_interacao_mentoria
  ON god_tasks (interacao_mentoria_id)
  WHERE interacao_mentoria_id IS NOT NULL;

-- 2. Trigger forward: compromisso → task automática (INSERT direto,
-- replica auto-categorização space/list do bridge_create_task)
CREATE OR REPLACE FUNCTION fn_create_task_from_compromisso()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
  v_responsavel    TEXT;
  v_mentorado_nome TEXT;
  v_fase           TEXT;
  v_space          TEXT;
  v_list           TEXT;
  v_data_fim       DATE;
  v_titulo         TEXT;
  v_descricao      TEXT;
BEGIN
  IF NEW.pendencia_tipo IS DISTINCT FROM 'compromisso_equipe' THEN RETURN NEW; END IF;
  IF NEW.mentorado_id IS NULL THEN RETURN NEW; END IF;

  -- Dedup via coluna nova
  IF EXISTS (SELECT 1 FROM god_tasks WHERE interacao_mentoria_id = NEW.id) THEN
    RETURN NEW;
  END IF;

  SELECT nome, fase_jornada INTO v_mentorado_nome, v_fase
  FROM mentorados WHERE id = NEW.mentorado_id;

  v_responsavel := COALESCE(
    NEW.autor_identificado,
    (SELECT consultor_responsavel FROM mentorados WHERE id = NEW.mentorado_id),
    'Suporte CASE'
  );

  IF v_responsavel IS NOT NULL
     AND LOWER(v_responsavel) NOT IN ('mentorado', LOWER(COALESCE(v_mentorado_nome, ''))) THEN
    v_space := 'space_gestao';
    v_list  := 'list_operacional';
  ELSE
    v_space := 'space_jornada';
    v_list  := CASE v_fase
      WHEN 'onboarding'  THEN 'list_onboarding'
      WHEN 'concepcao'   THEN 'list_concepcao'
      WHEN 'validacao'   THEN 'list_validacao'
      WHEN 'otimizacao'  THEN 'list_otimizacao'
      WHEN 'escala'      THEN 'list_escala'
      ELSE 'list_geral'
    END;
  END IF;

  v_data_fim := (NEW.created_at::date + COALESCE(NEW.prazo_estimado_dias, 3));
  v_titulo := 'Combinado: ' || LEFT(REGEXP_REPLACE(NEW.conteudo, '\s+', ' ', 'g'), 60);
  IF LENGTH(NEW.conteudo) > 60 THEN v_titulo := v_titulo || '...'; END IF;
  v_descricao := 'Detectado via WhatsApp em ' ||
                 to_char(NEW.created_at AT TIME ZONE 'America/Sao_Paulo', 'DD/MM HH24:MI BRT') ||
                 E'\n\nMensagem: "' || NEW.conteudo || '"' ||
                 CASE WHEN NEW.prazo_estimado_dias IS NOT NULL
                      THEN E'\n\nPrazo extraído: ' || NEW.prazo_estimado_dias::text || ' dia(s)'
                      ELSE E'\n\nSem prazo explícito — default +3 dias' END;

  INSERT INTO god_tasks (
    titulo, descricao, status, prioridade, responsavel,
    mentorado_id, mentorado_nome, data_fim,
    space_id, list_id, fonte,
    interacao_mentoria_id, auto_created, confianca_ia, tags
  ) VALUES (
    v_titulo, v_descricao, 'pendente', 'normal', v_responsavel,
    NEW.mentorado_id, v_mentorado_nome, v_data_fim,
    v_space, v_list, 'compromisso_auto',
    NEW.id, true, 1.0, ARRAY['combinado', 'auto']
  );

  RETURN NEW;
EXCEPTION WHEN OTHERS THEN
  RAISE WARNING 'fn_create_task_from_compromisso falhou pra interacao %: %', NEW.id, SQLERRM;
  RETURN NEW;
END;
$$;

-- 3. Trigger reverso: task concluída → fecha pendência
CREATE OR REPLACE FUNCTION fn_propagate_task_resolution()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
  IF OLD.status IS NOT DISTINCT FROM NEW.status THEN RETURN NEW; END IF;
  IF NEW.status <> 'concluida' THEN RETURN NEW; END IF;
  IF NEW.interacao_mentoria_id IS NULL THEN RETURN NEW; END IF;
  UPDATE interacoes_mentoria
     SET respondido       = true,
         respondido_em    = COALESCE(respondido_em, NOW()),
         status_pendencia = 'atendida',
         updated_at       = NOW()
   WHERE id = NEW.interacao_mentoria_id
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
  WHEN (NEW.status = 'concluida' AND NEW.interacao_mentoria_id IS NOT NULL)
  EXECUTE FUNCTION fn_propagate_task_resolution();

-- 4. Backfill com tipo certo (idempotente)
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
  r                RECORD;
  v_responsavel    TEXT;
  v_mentorado_nome TEXT;
  v_fase           TEXT;
  v_space          TEXT;
  v_list           TEXT;
  v_criadas        bigint := 0;
  v_existentes     bigint := 0;
  v_sem_mentor     bigint := 0;
BEGIN
  FOR r IN
    SELECT i.* FROM interacoes_mentoria i
     WHERE i.pendencia_tipo = 'compromisso_equipe'
       AND i.created_at >= NOW() - INTERVAL '30 days'
  LOOP
    IF r.mentorado_id IS NULL THEN v_sem_mentor := v_sem_mentor + 1; CONTINUE; END IF;
    IF EXISTS (SELECT 1 FROM god_tasks WHERE interacao_mentoria_id = r.id) THEN
      v_existentes := v_existentes + 1; CONTINUE;
    END IF;

    SELECT nome, fase_jornada INTO v_mentorado_nome, v_fase
    FROM mentorados WHERE id = r.mentorado_id;

    v_responsavel := COALESCE(
      r.autor_identificado,
      (SELECT consultor_responsavel FROM mentorados WHERE id = r.mentorado_id),
      'Suporte CASE'
    );

    IF v_responsavel IS NOT NULL
       AND LOWER(v_responsavel) NOT IN ('mentorado', LOWER(COALESCE(v_mentorado_nome, ''))) THEN
      v_space := 'space_gestao'; v_list := 'list_operacional';
    ELSE
      v_space := 'space_jornada';
      v_list := CASE v_fase
        WHEN 'onboarding' THEN 'list_onboarding'
        WHEN 'concepcao'  THEN 'list_concepcao'
        WHEN 'validacao'  THEN 'list_validacao'
        WHEN 'otimizacao' THEN 'list_otimizacao'
        WHEN 'escala'     THEN 'list_escala'
        ELSE 'list_geral'
      END;
    END IF;

    BEGIN
      INSERT INTO god_tasks (
        titulo, descricao, status, prioridade, responsavel,
        mentorado_id, mentorado_nome, data_fim,
        space_id, list_id, fonte,
        interacao_mentoria_id, auto_created, confianca_ia, tags
      ) VALUES (
        'Combinado: ' || LEFT(REGEXP_REPLACE(r.conteudo, '\s+', ' ', 'g'), 60) ||
          CASE WHEN LENGTH(r.conteudo) > 60 THEN '...' ELSE '' END,
        'Detectado via WhatsApp em ' ||
          to_char(r.created_at AT TIME ZONE 'America/Sao_Paulo', 'DD/MM HH24:MI BRT') ||
          E'\n\nMensagem: "' || r.conteudo || '"',
        'pendente', 'normal', v_responsavel,
        r.mentorado_id, v_mentorado_nome,
        (r.created_at::date + COALESCE(r.prazo_estimado_dias, 3)),
        v_space, v_list, 'compromisso_auto_backfill',
        r.id, true, 1.0, ARRAY['combinado', 'auto', 'backfill']
      );
      v_criadas := v_criadas + 1;
    EXCEPTION WHEN OTHERS THEN
      RAISE WARNING 'backfill_tasks falhou pra interacao %: %', r.id, SQLERRM;
    END;
  END LOOP;

  RETURN QUERY SELECT
    (v_criadas + v_existentes + v_sem_mentor)::bigint,
    v_criadas::bigint,
    v_existentes::bigint,
    v_sem_mentor::bigint;
END;
$$;
