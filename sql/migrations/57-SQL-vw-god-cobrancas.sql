-- ============================================================
-- Migration 57: view vw_god_cobrancas (expõe financeiro.cobrancas ao frontend)
-- Data: 2026-05-29
-- Motivo: a ficha do mentorado (aba Financeiro) não mostrava o histórico de
--   cobranças porque o schema 'financeiro' não é acessível via PostgREST/API.
--   Esta view no schema public dá acesso de leitura por mentorado.
-- ============================================================

CREATE OR REPLACE VIEW public.vw_god_cobrancas AS
SELECT
  id,
  mentorado_id,
  mes_referencia,
  data_vencimento,
  data_pagamento,
  valor,
  status,
  forma_recebimento,
  descricao,
  created_at,
  updated_at
FROM financeiro.cobrancas;

GRANT SELECT ON public.vw_god_cobrancas TO authenticated;
GRANT SELECT ON public.vw_god_cobrancas TO anon;
