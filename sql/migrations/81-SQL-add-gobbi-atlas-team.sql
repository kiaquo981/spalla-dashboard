-- ============================================================
-- Spalla Dashboard — Adiciona Felipe Gobbi + Atlas no time
-- 2026-05-18
-- ============================================================
-- CONTEXTO: Gobbi (5527999087857) e Atlas (bot, 5527988804209)
-- não estavam na lista canônica de telefones do time. Resultado:
-- msgs deles caíam como eh_equipe=false, indo pra "Aguardando
-- Resposta" indevidamente, e mentorados que eles respondiam
-- ficavam com pendências fantasma.
--
-- ESTE SCRIPT é idempotente — pode ser rodado N vezes.
-- ============================================================

-- 1. Backfill eh_equipe = true nas msgs dos 2 telefones
UPDATE interacoes_mentoria
SET eh_equipe = true
WHERE sender_phone IN ('5527999087857', '5527988804209')
  AND eh_equipe IS DISTINCT FROM true;

-- 2. Tira do "Aguardando Resposta" msgs do time
-- (msg do TIME nunca exige resposta de mentee)
UPDATE interacoes_mentoria
SET requer_resposta = false
WHERE sender_phone IN ('5527999087857', '5527988804209')
  AND requer_resposta = true
  AND respondido = false;

-- 3. Varre histórico e marca pendências fantasma
-- (mentees cujas msgs foram respondidas pelo Gobbi/Atlas mas
-- ficaram como aguardando porque eh_equipe estava errado)
SELECT * FROM fix_phantom_pendencias();

-- 4. Verificação — deve retornar 52/52/0 (Atlas) e 46/46/0 (Gobbi)
-- na data da execução original (2026-05-18). Conta pode crescer
-- conforme novas msgs chegarem antes de PR #687 deployar.
SELECT
  sender_phone,
  COUNT(*) AS total,
  COUNT(*) FILTER (WHERE eh_equipe = true) AS marcadas_equipe,
  COUNT(*) FILTER (WHERE requer_resposta = true AND respondido = false) AS ainda_em_aguardando
FROM interacoes_mentoria
WHERE sender_phone IN ('5527999087857', '5527988804209')
GROUP BY sender_phone;
