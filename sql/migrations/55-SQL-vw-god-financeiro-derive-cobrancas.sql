-- ============================================================
-- Migration 55: vw_god_financeiro DERIVADA de financeiro.cobrancas
-- Data: 2026-05-29
-- Motivo: a view lia status/contrato de case.mentorados (manual) e NUNCA
--   olhava financeiro.cobrancas → quem pagou (F2/F3) aparecia "SEM CONTRATO"/
--   "PENDENTE". Além disso faturamento_atual/meta_faturamento vivem em
--   case_archives.mentorados_financeiro (NÃO em case.mentorados).
-- Fix: JOIN mentorados_financeiro (faturamento/contrato/status manuais) +
--   derivar contrato_assinado e status_financeiro das cobranças reais,
--   preservando 'quitado' manual.
-- Reversível: def anterior em 54-SQL-vw-god-financeiro.sql.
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

  -- status manual de referência = mentorados_financeiro, fallback case.mentorados
  CASE
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) = 'quitado' THEN 'quitado'
    WHEN f.tem_atrasado                                                  THEN 'atrasado'
    WHEN COALESCE(f.qtd_cobrancas, 0) > 0                                THEN 'em_dia'
    ELSE COALESCE(mf.status_financeiro, m.status_financeiro, 'em_dia')
  END AS status_financeiro,

  CASE
    WHEN COALESCE(f.qtd_cobrancas, 0) > 0 THEN true
    ELSE COALESCE(mf.contrato_assinado, m.contrato_assinado, true)
  END AS contrato_assinado,

  COALESCE(mf.dia_pagamento, m.dia_pagamento)  AS dia_pagamento,
  COALESCE(mf.faturamento_atual, 0)            AS faturamento_atual,
  COALESCE(mf.meta_faturamento, 0)             AS meta_faturamento,

  -- extras derivados das cobranças
  COALESCE(f.qtd_cobrancas, 0) AS qtd_cobrancas,
  COALESCE(f.total_pago, 0)    AS total_pago_cobrancas,
  f.ultima_cobranca_mes,

  CASE
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) = 'quitado'    THEN false
    WHEN f.tem_atrasado                                                     THEN true
    WHEN COALESCE(f.qtd_cobrancas, 0) > 0                                   THEN false
    WHEN COALESCE(mf.contrato_assinado, m.contrato_assinado, true) = false  THEN true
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
    WHEN COALESCE(mf.status_financeiro, m.status_financeiro) = 'quitado'   THEN 4
    WHEN f.tem_atrasado                                                    THEN 1
    WHEN COALESCE(f.qtd_cobrancas,0) = 0
         AND COALESCE(mf.contrato_assinado, m.contrato_assinado,true)=false THEN 2
    ELSE 3
  END,
  m.nome;

GRANT SELECT ON vw_god_financeiro TO authenticated;
GRANT SELECT ON vw_god_financeiro TO anon;
