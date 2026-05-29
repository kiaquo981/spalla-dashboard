---
title: Deploy guide — ClickUp Mirror E1 (webhook) + E3 (reconcile)
type: runbook
status: ready
---

# Deploy — ClickUp Mirror E1 + E3

Pré-requisitos já satisfeitos (verificado 2026-05-29):
- Tabelas `god_task_activity_log`, `god_clickup_webhooks`, `god_clickup_sync_state` já existem.
- Bootstrap full rodou (702 tasks, 7/9 Tier2/3 populadas).
- Backend público: `https://web-production-2cde5.up.railway.app`.

**Zero migration nova.** Só env + registro de webhook + cron n8n.

## Passo 1 — Env vars no Railway

Adicionar no serviço backend:

| Var | Valor |
|---|---|
| `CLICKUP_WEBHOOK_SECRET` | (definido no Passo 3 — deixe vazio por ora) |
| `PUBLIC_BASE_URL` | `https://web-production-2cde5.up.railway.app` (default já no código) |
| `CRON_SECRET` | (já existe — reusado pelo reconcile) |

Confirme que `CLICKUP_API_TOKEN` e `CLICKUP_TEAM_ID` já estão setados (estão — bootstrap usou).

## Passo 2 — Deploy do código

Merge do PR → Railway redeploy automático. Endpoints novos:
- `POST /api/clickup/webhook` (público, HMAC)
- `POST /api/clickup/admin/register-webhook` (admin/integration)
- `GET  /api/clickup/admin/webhook-health` (admin/integration)
- `POST /api/cron/clickup-reconcile` (X-Cron-Secret)

## Passo 3 — Registrar o webhook no ClickUp

Com um JWT admin OU API key de integração:

```bash
curl -X POST https://web-production-2cde5.up.railway.app/api/clickup/admin/register-webhook \
  -H "Authorization: Bearer <JWT_ADMIN>"
```

Resposta retorna `secret` UMA VEZ. Copie-o:
```json
{ "ok": true, "webhook_id": "...", "secret": "<COPIE_ISTO>",
  "action_required": "set CLICKUP_WEBHOOK_SECRET to this secret in env and redeploy" }
```

→ Cole o `secret` em `CLICKUP_WEBHOOK_SECRET` no Railway → redeploy. A partir daí o
webhook valida HMAC corretamente. (Antes disso o endpoint responde 503/401 — seguro.)

## Passo 4 — Cron de reconcile no n8n (15min)

Importe `docs/n8n/clickup-reconcile-cron.json` no n8n e:
1. No node **HTTP Request**, header `X-Cron-Secret` = valor de `CRON_SECRET`.
2. Ative o workflow (Schedule 15min).

Reconcile full (ignora watermark) — rode manual aos domingos OU adicione um 2º Schedule
`0 3 * * 0` com body `{"full": true}`.

## Passo 5 — Validar

```bash
# health
curl https://web-production-2cde5.up.railway.app/api/clickup/admin/webhook-health \
  -H "Authorization: Bearer <JWT_ADMIN>"

# reconcile manual (dry_run não escreve)
curl -X POST https://web-production-2cde5.up.railway.app/api/cron/clickup-reconcile \
  -H "X-Cron-Secret: <CRON_SECRET>" -H "Content-Type: application/json" \
  -d '{"dry_run": true}'
```

Depois mexa numa task no ClickUp e confira que ela atualiza em `god_clickup_tasks`
(coluna `webhook_version` incrementa) + linha em `god_task_activity_log` com
`source='webhook'`, `outcome='applied'`.

## Notas de design

- **Webhook = re-fetch + `apply_task_snapshot(source='webhook')`** — mesmo applier
  idempotente do bootstrap/reconcile. O fetch single-task usa `include_attachments=true`,
  então **anexos passam a popular** (o gap do smoke do #768 fica resolvido pela via webhook).
- **Reconcile usa o endpoint bulk** (sem attachments) — anexos só pelo webhook.
- **Dedupe** via `god_task_activity_log.event_id` UNIQUE. Reentrega do ClickUp = no-op.
- **Stuck recovery**: o cron também varre bootstraps `outcome='stuck'` (E0.S11) ou
  `running` há >30min e dispara resume automático. Railway restart no meio do bootstrap
  não precisa mais de intervenção manual.
