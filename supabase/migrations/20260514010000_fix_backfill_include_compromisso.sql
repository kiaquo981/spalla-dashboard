-- ─────────────────────────────────────────────────────────────────────────
-- Fix backfill_pendencia_tipo_30d(): capturar compromisso_equipe retroativo.
--
-- Bug original (migration 20260514000000): a função filtrava
--   WHERE requer_resposta = true AND respondido = false
-- antes do CASE. Isso descartava TODOS os compromissos da equipe — porque
-- o classifier v34 não seta requer_resposta=true em compromisso ("vou
-- mandar amanhã" não exige resposta, só ação futura).
--
-- Resultado prático: backfill rodado em 14/05 só pegou 8 dúvidas e zero
-- compromissos, embora existam centenas de "te mando amanhã" no histórico.
--
-- Fix: remover o pre-filtro restritivo, deixar o CASE decidir caso a caso.
-- Compromissos da equipe agora não exigem requer_resposta. Pendências do
-- mentee continuam exigindo (mantém o critério original pra esses tipos).
-- ─────────────────────────────────────────────────────────────────────────

CREATE OR REPLACE FUNCTION backfill_pendencia_tipo_30d()
RETURNS TABLE (
  total_processadas      bigint,
  marcadas_duvida        bigint,
  marcadas_compromisso   bigint,
  marcadas_cobranca      bigint,
  marcadas_bloqueio      bigint,
  marcadas_solicitacao   bigint
)
LANGUAGE plpgsql
AS $$
DECLARE
  -- Patterns devem permanecer SINCRONIZADOS com o node "Classificar e
  -- Enriquecer Completo" do v34 (campo jsCode, blocos A e regexes da
  -- classificacao.indicadores).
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
             -- Equipe com planejamento explícito → compromisso (NÃO exige
             -- requer_resposta — esse é o fix vs migration anterior).
             WHEN COALESCE(i.eh_equipe, false) = true
              AND LOWER(i.conteudo) ~ re_planejou_acao THEN 'compromisso_equipe'

             -- Equipe pedindo coisa do mentee → cobrança (só conta se de
             -- fato o sistema marcou que requer ação).
             WHEN COALESCE(i.eh_equipe, false) = true
              AND (i.requer_resposta OR i.requer_acao_equipe)
              AND (LOWER(i.conteudo) ~ re_pediu_material OR LOWER(i.conteudo) ~ re_pediu_call) THEN 'cobranca_mentee'

             -- Mentee — bloqueio explícito tem prioridade sobre outros.
             WHEN COALESCE(i.eh_equipe, false) = false
              AND (i.requer_resposta OR i.requer_acao_equipe)
              AND (LOWER(i.conteudo) ~ re_dificuldade OR LOWER(i.conteudo) ~ re_travamento) THEN 'bloqueio'

             -- Mentee pedindo material/call.
             WHEN COALESCE(i.eh_equipe, false) = false
              AND (i.requer_resposta OR i.requer_acao_equipe)
              AND (LOWER(i.conteudo) ~ re_pediu_material OR LOWER(i.conteudo) ~ re_pediu_call) THEN 'solicitacao_mentee'

             -- Mentee fazendo pergunta. Filtro de tamanho >=15 alinhado
             -- com ehPerguntaReal() do classifier v34.
             WHEN COALESCE(i.eh_equipe, false) = false
              AND (i.requer_resposta OR i.requer_acao_equipe)
              AND (i.conteudo LIKE '%?%' OR LOWER(i.conteudo) ~ re_pergunta_keys)
              AND LENGTH(i.conteudo) >= 15 THEN 'duvida'

             ELSE NULL
           END,
           pendencia_origem = 'backfill_sql',
           updated_at = NOW()
     -- Idempotente: só processa o que ainda está NULL.
     WHERE i.pendencia_tipo IS NULL
       AND i.created_at >= NOW() - INTERVAL '30 days'
    RETURNING pendencia_tipo
  )
  SELECT
    COUNT(*)                                                       AS total_processadas,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'duvida')              AS marcadas_duvida,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'compromisso_equipe')  AS marcadas_compromisso,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'cobranca_mentee')     AS marcadas_cobranca,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'bloqueio')            AS marcadas_bloqueio,
    COUNT(*) FILTER (WHERE pendencia_tipo = 'solicitacao_mentee')  AS marcadas_solicitacao
  FROM atualizadas;
END;
$$;
