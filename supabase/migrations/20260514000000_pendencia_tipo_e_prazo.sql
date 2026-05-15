-- ─────────────────────────────────────────────────────────────────────────
-- Migration: pendencia_tipo + prazo_estimado_dias em interacoes_mentoria
--
-- Contexto: PRD-FILTROS-PENDENCIAS-COMBINADOS-2026-05-13.md (adendo v34).
-- Hoje "pendência" = requer_resposta=true AND respondido=false, misturando
-- 3 coisas: dúvida do mentee, compromisso da equipe, cobrança equipe→mentee.
-- Painel WA Pendências usa `direcao` (team_to_mentee | mentee_to_team) mas
-- isso não distingue compromisso (equipe prometeu) de cobrança (equipe pediu).
--
-- A taxonomia explícita é preenchida no n8n Scraper v34 (node "Classificar
-- e Enriquecer Completo") cruzando indicadores existentes + eh_equipe.
-- Esta migration adiciona as colunas, atualiza a view de pendências, e
-- cria função de backfill pra rodar 1x no histórico dos últimos 30d.
-- ─────────────────────────────────────────────────────────────────────────

-- 1. Colunas novas (não-bloqueante: DEFAULT NULL, sem CHECK constraint).
--    Adicionar CHECK constraint só após backfill + estabilização do v34.
ALTER TABLE interacoes_mentoria
  ADD COLUMN IF NOT EXISTS pendencia_tipo       TEXT,
  ADD COLUMN IF NOT EXISTS prazo_estimado_dias  INTEGER,
  ADD COLUMN IF NOT EXISTS pendencia_origem     TEXT;
  -- pendencia_origem: 'v34_regex' | 'backfill_sql' | 'manual_ui' | 'clickup_sync'

COMMENT ON COLUMN interacoes_mentoria.pendencia_tipo IS
  'Taxonomia de pendência. Valores: duvida | compromisso_equipe | cobranca_mentee | solicitacao_mentee | bloqueio. NULL = não é pendência ou ainda não classificada.';
COMMENT ON COLUMN interacoes_mentoria.prazo_estimado_dias IS
  'Prazo extraído da mensagem (0=hoje, 1=amanhã, ...). NULL = sem prazo explícito.';
COMMENT ON COLUMN interacoes_mentoria.pendencia_origem IS
  'Quem preencheu pendencia_tipo. Pra auditoria de precisão da heurística.';

-- Índice parcial: queries de painel/cron varrem WHERE pendencia_tipo IS NOT NULL.
CREATE INDEX IF NOT EXISTS idx_interacoes_pendencia_tipo
  ON interacoes_mentoria (pendencia_tipo, mentorado_id, created_at DESC)
  WHERE pendencia_tipo IS NOT NULL;

-- 2. Atualizar vw_god_pendencias pra expor pendencia_tipo + prazo.
--    Mantém todos os campos existentes (frontend não quebra).
DROP VIEW IF EXISTS vw_god_pendencias CASCADE;
CREATE OR REPLACE VIEW vw_god_pendencias AS
SELECT
  m.id                                                             AS mentorado_id,
  m.nome                                                           AS mentorado_nome,
  m.consultor_responsavel,
  m.grupo_whatsapp_id,
  i.id                                                             AS interacao_id,
  LEFT(i.conteudo, 200)                                            AS conteudo_truncado,
  i.message_type                                                   AS tipo_interacao,
  i.urgencia_resposta,
  i.created_at,
  ROUND(EXTRACT(EPOCH FROM (NOW() - i.created_at)) / 3600, 1)      AS horas_pendente,
  CASE
    WHEN EXTRACT(EPOCH FROM (NOW() - i.created_at)) / 3600 > 48 THEN 'critico'
    WHEN EXTRACT(EPOCH FROM (NOW() - i.created_at)) / 3600 > 24 THEN 'alto'
    WHEN EXTRACT(EPOCH FROM (NOW() - i.created_at)) / 3600 > 12 THEN 'medio'
    ELSE 'baixo'
  END                                                              AS prioridade_calculada,
  COALESCE(i.eh_equipe, false)                                     AS eh_equipe,
  i.autor_identificado,
  CASE
    WHEN COALESCE(i.eh_equipe, false) THEN 'team_to_mentee'
    ELSE 'mentee_to_team'
  END                                                              AS direcao,
  -- Novos campos da taxonomia explícita
  i.pendencia_tipo,
  i.prazo_estimado_dias,
  i.pendencia_origem,
  -- Data calculada do prazo (NULL se sem prazo extraído)
  CASE
    WHEN i.prazo_estimado_dias IS NOT NULL
    THEN (i.created_at::date + i.prazo_estimado_dias)
    ELSE NULL
  END                                                              AS prazo_data,
  -- Flag: está atrasado em relação ao prazo extraído?
  CASE
    WHEN i.prazo_estimado_dias IS NOT NULL
     AND (i.created_at::date + i.prazo_estimado_dias) < CURRENT_DATE
    THEN true
    ELSE false
  END                                                              AS prazo_estourado
FROM interacoes_mentoria i
JOIN mentorados m ON i.mentorado_id = m.id
WHERE i.requer_resposta = true
  AND i.respondido      = false
  AND m.ativo           = true
  AND m.cohort IS DISTINCT FROM 'tese'
ORDER BY i.created_at ASC;

GRANT SELECT ON vw_god_pendencias TO authenticated, anon;

-- 3. Recriar fn_god_alerts (foi dropada com CASCADE pela view)
--    Definição idêntica à 20260424000000, sem mudança de lógica.
--    Se alguma migration mais recente alterou fn_god_alerts, ajustar aqui.
CREATE OR REPLACE FUNCTION fn_god_alerts()
RETURNS TABLE (
  alerta_tipo       text,
  severidade        text,
  mentorado_id      integer,
  mentorado_nome    text,
  descricao         text,
  valor_referencia  text,
  data_referencia   timestamptz
)
LANGUAGE plpgsql
STABLE
AS $$
BEGIN
  RETURN QUERY
  SELECT q.a_tipo, q.a_sev, q.a_mid, q.a_nome, q.a_desc, q.a_val, q.a_data
  FROM (
    SELECT
      'sem_resposta'::text AS a_tipo,
      CASE
        WHEN gp.horas_pendente > 48 THEN 'critico'
        WHEN gp.horas_pendente > 24 THEN 'alto'
        ELSE 'medio'
      END::text                                                    AS a_sev,
      gp.mentorado_id::integer                                     AS a_mid,
      gp.mentorado_nome::text                                      AS a_nome,
      ('Mensagem pendente ha ' || ROUND(gp.horas_pendente) || 'h')::text AS a_desc,
      gp.horas_pendente::text                                      AS a_val,
      gp.created_at                                                AS a_data
    FROM vw_god_pendencias gp
    WHERE gp.horas_pendente > 12

    UNION ALL

    SELECT
      'sem_call'::text,
      CASE
        WHEN go2.dias_desde_call > 30 THEN 'critico'
        WHEN go2.dias_desde_call > 21 THEN 'alto'
        WHEN go2.ultima_call_data IS NULL THEN 'alto'
        ELSE 'medio'
      END::text,
      go2.id::integer,
      go2.nome::text,
      CASE
        WHEN go2.ultima_call_data IS NULL THEN 'Nunca fez call individual'
        ELSE 'Sem call ha ' || go2.dias_desde_call || ' dias'
      END::text,
      COALESCE(go2.dias_desde_call::text, 'N/A'),
      go2.ultima_call_data
    FROM vw_god_overview go2
    WHERE go2.dias_desde_call > 21
       OR go2.ultima_call_data IS NULL

    UNION ALL

    SELECT
      'tarefas_atrasadas'::text,
      CASE
        WHEN go3.tarefas_atrasadas > 5 THEN 'critico'
        WHEN go3.tarefas_atrasadas > 3 THEN 'alto'
        ELSE 'medio'
      END::text,
      go3.id::integer,
      go3.nome::text,
      (go3.tarefas_atrasadas || ' tarefa(s) atrasada(s)')::text,
      go3.tarefas_atrasadas::text,
      NOW()
    FROM vw_god_overview go3
    WHERE go3.tarefas_atrasadas > 2
  ) q;
END;
$$;

GRANT EXECUTE ON FUNCTION fn_god_alerts() TO authenticated, anon;

-- ─────────────────────────────────────────────────────────────────────────
-- 4. Função de backfill — aplica a mesma lógica do v34 (regex JS) em
--    Postgres puro pra popular pendencia_tipo nos últimos 30d.
--
-- Esta função é IDEMPOTENTE: roda sobre WHERE pendencia_tipo IS NULL,
-- entao re-execução não duplica. Pode rodar quantas vezes precisar.
--
-- USO (manual, 1x após deploy):
--   SELECT * FROM backfill_pendencia_tipo_30d();
-- ─────────────────────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION backfill_pendencia_tipo_30d()
RETURNS TABLE (
  total_processadas  bigint,
  marcadas_duvida    bigint,
  marcadas_compromisso bigint,
  marcadas_cobranca  bigint,
  marcadas_bloqueio  bigint,
  marcadas_solicitacao bigint
)
LANGUAGE plpgsql
AS $$
DECLARE
  -- Patterns espelham exatamente o classifier do v34
  -- (node "Classificar e Enriquecer Completo"). Manter sincronizado.
  re_planejou_acao  TEXT := '\b(vou fazer|vou gravar|vou começar|vou terminar|vou finalizar|pretendo|planejo|essa semana|hoje eu|amanhã eu|próximo passo|vou enviar|vou postar|vou criar|vou mandar|te mando|posso mandar|posso enviar|fica de|combinad[oa])\b';
  re_pediu_material TEXT := '\b(pode enviar|tem o material|cadê o link|onde está|preciso do|link do|me manda)\b';
  re_pediu_call     TEXT := '\b(marcar call|agenda call|reunião|vamos conversar|podemos conversar)\b';
  re_dificuldade    TEXT := '\b(não consigo|nao consigo|empacad|travad|dificuldade|não sei como|nao sei como|complicado|dúvida sobre|duvida sobre|preciso de ajuda|me ajuda|socorro|difícil)\b';
  re_travamento     TEXT := '\b(travado|parado|empacado|não sai do lugar|nao sai do lugar|estagnado)\b';
  re_pergunta_keys  TEXT := '\b(pode|consegue|tem como|onde|como|qual|quando|quem|por que|porque|explicar)\b';
BEGIN
  RETURN QUERY
  WITH atualizadas AS (
    UPDATE interacoes_mentoria i
       SET pendencia_tipo = CASE
             -- Equipe escrevendo + planejou ação ⇒ COMPROMISSO da equipe
             WHEN COALESCE(i.eh_equipe, false) = true
              AND LOWER(i.conteudo) ~ re_planejou_acao THEN 'compromisso_equipe'
             -- Equipe pedindo coisa do mentee (raro mas existe)
             WHEN COALESCE(i.eh_equipe, false) = true
              AND (LOWER(i.conteudo) ~ re_pediu_material OR LOWER(i.conteudo) ~ re_pediu_call) THEN 'cobranca_mentee'
             -- Mentee perguntou (interrogação OU keywords de pergunta)
             WHEN COALESCE(i.eh_equipe, false) = false
              AND (i.conteudo LIKE '%?%' OR LOWER(i.conteudo) ~ re_pergunta_keys)
              AND LENGTH(i.conteudo) >= 15 THEN 'duvida'
             -- Mentee pediu material/call ⇒ solicitação
             WHEN COALESCE(i.eh_equipe, false) = false
              AND (LOWER(i.conteudo) ~ re_pediu_material OR LOWER(i.conteudo) ~ re_pediu_call) THEN 'solicitacao_mentee'
             -- Mentee travado / com dificuldade
             WHEN COALESCE(i.eh_equipe, false) = false
              AND (LOWER(i.conteudo) ~ re_dificuldade OR LOWER(i.conteudo) ~ re_travamento) THEN 'bloqueio'
             ELSE NULL
           END,
           pendencia_origem = 'backfill_sql',
           updated_at = NOW()
     WHERE i.pendencia_tipo IS NULL
       AND i.requer_resposta = true
       AND COALESCE(i.respondido, false) = false
       AND i.created_at >= NOW() - INTERVAL '30 days'
    RETURNING pendencia_tipo
  )
  SELECT
    COUNT(*)                                             AS total_processadas,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'duvida')    AS marcadas_duvida,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'compromisso_equipe') AS marcadas_compromisso,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'cobranca_mentee')    AS marcadas_cobranca,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'bloqueio')           AS marcadas_bloqueio,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'solicitacao_mentee') AS marcadas_solicitacao
  FROM atualizadas;
END;
$$;

COMMENT ON FUNCTION backfill_pendencia_tipo_30d() IS
  'Backfill 1-shot pra popular pendencia_tipo nas pendências em aberto dos últimos 30 dias. Idempotente (only acts on rows WHERE pendencia_tipo IS NULL). Replica regex do v34 node "Classificar e Enriquecer Completo". Rodar APÓS deploy do patch v34, não antes — senão IA do v34 sobrescreve com valores diferentes.';
