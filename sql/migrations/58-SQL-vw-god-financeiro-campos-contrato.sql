-- ============================================================
-- Migration 58: vw_god_financeiro expõe campos de contrato (valor/condição/1ºpgto)
-- Data: 2026-05-30
-- Motivo: a ficha do mentorado (aba Financeiro) lia status/contrato/valor de
--   profile.* (RPC fn_god_mentorado_deep), que vem desatualizado/null → mostrava
--   "—" e "✗ Não assinado" mesmo pra quem pagou tudo (ex: André 185 quitado).
--   A view já faz JOIN com mentorados_financeiro; basta expor os campos restantes
--   pro frontend ler tudo da fonte correta.
-- Adiciona: valor_contrato, condicao_acordada, data_primeiro_pagamento,
--   data_contrato_assinado, parcelas_total, parcelas_pagas.
-- Reversível: def anterior em 56-SQL-vw-god-financeiro-respeita-status-manual.sql.
-- ============================================================

DROP VIEW IF EXISTS vw_god_financeiro CASCADE;

CREATE VIEW vw_god_financeiro AS
WITH fin AS (
  SELECT
    mentorado_id,
    COUNT(*)                                   AS qtd_cobrancas,
    SUM(valor) FILTER (WHERE status = 'pago')  AS total_pago,
    MAX(mes_referencia)                        AS ultima_cobranca_mes,
    BOOL_OR(status NOT IN ('pago','cancelado')
            AND mes_referencia < to_char(current_date, 'YYYY-MM')) AS tem_atrasado
  FROM financeiro.cobrancas
  GROUP BY mentorado_id
)
SELECT
  m.id,
  m.nome,
  m.instagram,
  m.fase_jornada,
  m.cohort,

  CASE
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) IN ('quitado','atrasado','cancelado')
         THEN COALESCE(mf.status_financeiro, m.status_financeiro)
    WHEN f.tem_atrasado                    THEN 'atrasado'
    WHEN COALESCE(f.qtd_cobrancas, 0) > 0  THEN 'em_dia'
    ELSE COALESCE(mf.status_financeiro, m.status_financeiro, 'em_dia')
  END AS status_financeiro,

  CASE
    WHEN COALESCE(f.qtd_cobrancas, 0) > 0 THEN true
    ELSE COALESCE(mf.contrato_assinado, m.contrato_assinado, true)
  END AS contrato_assinado,

  COALESCE(mf.dia_pagamento, m.dia_pagamento)  AS dia_pagamento,
  COALESCE(mf.faturamento_atual, 0)            AS faturamento_atual,
  COALESCE(mf.meta_faturamento, 0)             AS meta_faturamento,

  -- Campos de contrato (de mentorados_financeiro) — NOVOS na 58
  mf.valor_contrato,
  mf.condicao_acordada,
  mf.data_primeiro_pagamento,
  mf.data_contrato_assinado,
  mf.parcelas_total,
  mf.parcelas_pagas,

  COALESCE(f.qtd_cobrancas, 0) AS qtd_cobrancas,
  COALESCE(f.total_pago, 0)    AS total_pago_cobrancas,
  f.ultima_cobranca_mes,

  CASE
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) = 'quitado'   THEN false
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) IN ('atrasado','cancelado') THEN true
    WHEN f.tem_atrasado                                                    THEN true
    WHEN COALESCE(f.qtd_cobrancas, 0) > 0                                  THEN false
    WHEN COALESCE(mf.contrato_assinado, m.contrato_assinado, true) = false THEN true
    ELSE false
  END AS acao_pendente,

  fl.ultimo_log_data,
  fl.ultimo_log_obs,
  fl.ultimo_log_by

FROM "case".mentorados m
LEFT JOIN "case_archives".mentorados_financeiro mf ON mf.mentorado_id = m.id
LEFT JOIN fin f ON f.mentorado_id = m.id
LEFT JOIN LATERAL (
  SELECT created_at AS ultimo_log_data,
         observacao AS ultimo_log_obs,
         changed_by AS ultimo_log_by
  FROM god_financial_logs
  WHERE mentorado_id = m.id
  ORDER BY created_at DESC
  LIMIT 1
) fl ON true

WHERE m.ativo = true AND m.cohort IS DISTINCT FROM 'tese'
ORDER BY
  CASE
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) = 'atrasado' OR f.tem_atrasado THEN 1
    WHEN COALESCE(f.qtd_cobrancas,0) = 0
         AND COALESCE(mf.contrato_assinado, m.contrato_assinado,true)=false               THEN 2
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) = 'quitado'                   THEN 4
    ELSE 3
  END,
  m.nome;

GRANT SELECT ON vw_god_financeiro TO authenticated;
GRANT SELECT ON vw_god_financeiro TO anon;
