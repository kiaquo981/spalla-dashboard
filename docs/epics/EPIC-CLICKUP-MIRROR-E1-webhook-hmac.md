# Épico E1 — Webhook handler + HMAC + 25 eventos

- **ID:** EPIC-CLICKUP-MIRROR-E1-2026-05-26
- **Data:** 2026-05-26
- **Autor:** Bob (Strategist) / aiox-pm
- **Status:** Pronto para `@sm *create-next-story` (após E0 completo)
- **Dependências:** **E0 obrigatório** (schema completo + `apply_task_snapshot` + `ClickUpClient` precisam existir)
- **Companion docs:**
  - PRD §5.4, §5.5, §10 (AC-1, AC-3, AC-5, AC-7) — `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
  - SPEC §3, §6, §9 — `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
  - Gate PO v2 §findings §5, §6 — `docs/gates/PO-GATE-CLICKUP-MIRROR-V2-2026-05-26.md`
- **Iniciativa:** ClickUp → Spalla Mirror 100% (One-Way Passive)

---

## 1. Resumo executivo

Transformar o webhook do ClickUp num **espelho live**. Hoje o endpoint `/api/clickup/webhook` em `14-APP-server.py` responde mas cobre só 3 eventos (status, prioridade, descrição). Este épico expande pra **25 eventos** (criação, deleção, comments, attachments, checklist, time, assignees, tags, custom fields, datas, estrutura) + adiciona **segurança HMAC** + **dedupe por event_id** + **registro automático do webhook no ClickUp**.

Depois deste épico, quando Queila comenta numa task no ClickUp, o comentário cai em `god_task_comments` em ≤2s com `clickup_comment_id`, `author`, `texto`. Frontend (E5) consome esses dados.

**Por que importa:** sem isso, Spalla continua mostrando dado de ontem. Mariza precisa abrir ClickUp pra qualquer comentário/decisão não-status. Resolver isso é o coração da iniciativa.

## 2. Escopo

### IN
- HMAC SHA-256 validação no endpoint webhook (header `X-Signature`)
- Dedupe por `event_id` único (composição `webhook_id:history_items[0].id:task_id`)
- Persistência de TODO payload em `god_task_activity_log` antes de processar (audit + replay)
- Módulo `clickup_events.py` com classes `EventHandler` cobrindo:
  - **Task events** (14): `taskCreated`, `taskUpdated`, `taskDeleted`, `taskStatusUpdated`, `taskPriorityUpdated`, `taskMoved`, `taskAssigneeUpdated`, `taskDueDateUpdated`, `taskStartDateUpdated`, `taskTimeEstimateUpdated`, `taskTimeTrackedUpdated`, `taskTagUpdated`, `taskTagRemoved`, `taskCustomFieldUpdated`
  - **Comment events** (3): `taskCommentPosted`, `taskCommentUpdated`, `taskCommentDeleted`
- Endpoint `POST /api/clickup/admin/register-webhook` (auth admin) — chama `clickup.register_webhook()` com lista completa de eventos + secret recém-gerado + deleta webhooks antigos do mesmo host
- Endpoint `GET /api/clickup/admin/webhook-health` — status + last_event_at + fail_count + eventos/hora
- Auto-healing: cron `clickup-watchdog` (5min) re-registra se `seconds_since_last_event > 3600` ou `fail_count >= 5`
- Endpoint `POST /api/admin/clickup/replay/{event_id}` — reprocessa evento marcado como erro

### OUT
- **Attachment events** (`taskAttachmentPosted`) — fica em E2 (precisa Storage + worker)
- **Checklist events** (6) — fica em E2
- **Structure events** (`listCreated`, `folderCreated`, `spaceCreated` etc.) — fica em E2
- Reconciler 15min — E3
- Frontend (long-poll, indicador de sync) — E5

## 3. Pré-requisitos

- **E0 completo:** schema com `god_task_activity_log`, `god_clickup_webhooks`, `god_task_assignees`, `god_task_comments` estendido, `apply_task_snapshot` disponível
- Endpoint público HTTPS funcionando (`PUBLIC_BASE_URL` env)
- Token ClickUp com permissão de criação/deleção de webhooks no team
- `CLICKUP_WEBHOOK_SECRET` definido (será gerado no register-webhook + atualizado em env)
- 1 fixture de payload **real** do ClickUp por evento (capturar via webhook.site ou tail de log durante teste manual no workspace) — não inventar payloads

## 4. Requisitos funcionais cobertos

**Do PRD v2:**
- RF-30 (HMAC SHA-256)
- RF-31 (dedupe por event_id)
- RF-32 (persistir payload antes de processar)
- RF-33 (14 eventos task)
- RF-34 (3 eventos comment)
- RF-38 (`taskCreated` sem operon_id → inserir nova row resolvendo list_id/folder_id/space_id/mentorado_id)
- RF-39 (`taskDeleted` → `archived=true`, sem DELETE físico)
- RF-40 (auto-registro webhook)
- RF-41 (health-check endpoint)
- RF-42 (auto-healing)
- RF-43 (deploy idempotente atualiza/cria sem manual)
- RNF-1 (handler responde ≤200ms — processamento async via thread/queue interna)
- RNF-5 (HMAC obrigatório — sem secret = 401)
- RNF-7 (logs estruturados JSON)
- RNF-11 (latência ponta-a-ponta ≤5s p95)

**Não cobertos aqui:**
- RF-35..37 (attachment, checklist, structure) — E2
- RF-50..56 (reconciler) — E3
- RF-70..76 (frontend) — E5

## 5. Critérios de aceite

### Do PRD §10 cobertos
- **AC-1** (parcial) — Comento no ClickUp → vejo em `god_task_comments` em ≤5s (sem frontend; medido via SELECT após webhook). Visualização no drawer fica em E5.
- **AC-3** (parcial) — Crio task no ClickUp → aparece em `god_tasks` em ≤5s na list correta. Sidebar fica em E5.
- **AC-5** — `/api/clickup/admin/webhook-health` mostra `last_event_at < 60s` em estado saudável.
- **AC-7** (parcial) — `taskCustomFieldUpdated` chega no Spalla em ≤5s e popula `god_task_field_values`. Reconcile semanal full mode (defs) fica em E3.

### Específicos do épico
- **AC-E1.1** — Webhook sem header `X-Signature` ou com signature inválida retorna 401 + log security event. **Nunca** retorna 200 nesse caso.
- **AC-E1.2** — Mesmo evento postado 2× (replay) é deduplicado: primeiro POST processa + retorna 200 `{outcome:"applied"}`; segundo retorna 200 `{deduped:true}` sem efeito na tabela alvo.
- **AC-E1.3** — Cada um dos 17 eventos (14 task + 3 comment) tem fixture de payload real do ClickUp + teste unitário que aplica e valida estado final em `god_*`.
- **AC-E1.4** — `apply_task_snapshot` rodado 3× com mesmo payload produz mesmo estado em `god_tasks` (idempotência).
- **AC-E1.5** — `register-webhook` deleta webhooks antigos apontando pro `PUBLIC_BASE_URL` antes de criar novo (single source de truth no ClickUp).
- **AC-E1.6** — Cron `clickup-watchdog` rodando 5min: simular webhook caído (apontar pra URL 404 manualmente) → após 1h, watchdog detecta `fail_count>=5` → re-registra automaticamente.
- **AC-E1.7** — Handler responde 200 em ≤200ms (processamento da tabela espelho via thread em background; resposta HTTP devolve imediatamente após `INSERT god_task_activity_log`).
- **AC-E1.8** — Latência ponta-a-ponta medida: dispara webhook → aparecer em SELECT `god_task_comments` ≤2s p50, ≤5s p95.

## 6. Stories sugeridas (7 stories)

| # | Título | Objetivo de 1 linha |
|---|--------|----------------------|
| E1.S1 | HMAC validation + dedupe + activity_log pipeline | Pipeline §3.2 SPEC: ler body → HMAC → event_id → activity_log INSERT → dispatch |
| E1.S2 | EventHandler base + 14 task handlers | `clickup_events.py` com classe + métodos `task_created`, `task_updated`, etc. usando `apply_task_snapshot` |
| E1.S3 | 3 comment handlers (post/update/delete) | `comment_posted` insere em `god_task_comments` com `clickup_comment_id` UNIQUE |
| E1.S4 | Endpoint /api/clickup/admin/register-webhook | Deleta antigos + cria novo com 17 eventos + persiste em `god_clickup_webhooks` |
| E1.S5 | Endpoint /api/clickup/admin/webhook-health + replay | Dashboard data (events_last_hour, fail_count) + replay manual de eventos com erro |
| E1.S6 | Cron clickup-watchdog (5min auto-healing) | `apscheduler` job que detecta degradação + re-registra |
| E1.S7 | Logs estruturados JSON + load test 1k/min | RNF-7 logging + teste de carga RNF-1 (latência <200ms sustained) |

## 7. Definition of Done do épico

- [ ] 17 eventos cobertos (14 task + 3 comment) com fixture real + unit test cada
- [ ] HMAC validado em 100% das requisições (teste: 1 mismatch → 401)
- [ ] Dedupe testado: mesmo `event_id` 2× → segundo é no-op
- [ ] `god_task_activity_log` registra TODO evento (audit completo)
- [ ] `register-webhook` rodado em prod, retorna `webhook_id` salvo em `god_clickup_webhooks`
- [ ] `webhook-health` retorna JSON com last_event_at, fail_count, events_last_hour
- [ ] Cron watchdog ativo no `apscheduler` do backend
- [ ] Logs JSON estruturados em todos os handlers (campo `outcome`, `latency_ms`, `event_id`)
- [ ] Load test: 1k webhooks/min × 5min → p99 ≤500ms, zero HMAC mismatch, zero deadlock
- [ ] Dogfood semana: Mariza valida 1 dia inteiro vendo comments aparecerem no SELECT (sem frontend ainda)
- [ ] Rollback procedure documentado (§9)

## 8. Riscos específicos

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| Payload real do ClickUp tem campos não documentados | Alta | Médio | Persistir `raw JSONB` em `activity_log` + comments; fixture cobre cada tipo capturado live |
| HMAC mismatch silencioso (algoritmo errado, encoding) | Média | Alto | Teste com payload real ClickUp + secret real; `hmac.compare_digest` em vez de `==` |
| Handler trava em DB lento → resposta >200ms → ClickUp marca falha | Média | Médio | Processamento em thread/queue interna; HTTP responde após `activity_log INSERT` apenas |
| Auto-healing entra em loop (re-registra, falha, re-registra) | Baixa | Médio | Cooldown 10min entre re-registros; alert Discord após 3 falhas consecutivas |
| Token bucket compartilhado quebra durante register-webhook | Baixa | Baixo | `register-webhook` usa <5 calls; bucket de 90/min absorve |
| Webhook antigo do v1 (3 eventos) continua disparando em paralelo | Média | Médio | `register-webhook` deleta antigos do mesmo `PUBLIC_BASE_URL` antes de criar novo (single source) |
| `apply_task_snapshot` quebra pra `taskMoved` (mudar list_id+folder_id) | Média | Médio | Teste específico: taskMoved entre lists em folders diferentes; verifica FK consistency |
| Custom field DEFINITION nova (não só value) chega via webhook | Média | Baixo | `taskCustomFieldUpdated` carrega def inline; upsert `god_task_field_defs` se `clickup_field_id` desconhecido |

## 9. Rollback procedure

**Se webhook handler novo quebrar em prod:**
1. `POST /api/clickup/admin/register-webhook` com `events=['taskUpdated','taskStatusUpdated','taskPriorityUpdated']` (lista v1 original) — webhook continua funcional mas reduzido.
2. OU: Deletar webhook no ClickUp manualmente via dashboard → eventos não chegam mais → reconciler (E3) cobre o gap. Por isso E3 é dependência de "rollback gracioso" em prod.
3. Reverter código: `git revert` do commit que adicionou `clickup_events.py`; endpoint volta a usar lógica v1.

**Se HMAC introduzir 401 em fluxo legítimo:**
1. Feature flag `CLICKUP_WEBHOOK_HMAC_REQUIRED=false` (default true) — desabilita validação temporariamente.
2. Investigar mismatch (capturar body+signature real, comparar com `hmac.new(secret, body, sha256).hexdigest()` manualmente).

**Se auto-healing entra em loop:**
1. Desativar cron watchdog: `apscheduler.remove_job('clickup-watchdog')`.
2. Re-registrar manualmente via endpoint quando estável.

**Sinal de "rollback necessário":**
- Erro 5xx em >5% das requisições webhook em 10min
- `god_task_activity_log.outcome='error'` em >20% dos eventos da última hora
- ClickUp dashboard mostra webhook com >10 falhas seguidas

## 10. Issues do gate PO v2 endereçados

- **I-13** (LOW) — Race bootstrap vs webhook IN: este épico **só registra webhook depois** de E0 completo (RF-28). Story E1.S4 inclui: "Antes de criar webhook novo, deletar webhook antigo do mesmo host (se existir)" — single-source garantido durante cutover.
- Sem novos issues introduzidos.

## 11. Estimativa

| Cenário | Dias úteis |
|---------|------------|
| Low (fixtures fáceis de capturar, handlers diretos) | **3** |
| Likely (1-2 eventos com payload weird, HMAC ajuste de encoding) | **4** |
| High (taskMoved/taskCustomFieldUpdated complicados, load test revela deadlock) | **5** |

Risk-adjusted Pax: 4-5d ⚠.

## 12. Sequenciamento

```
E1.S1 (pipeline HMAC+dedupe+log) ─────────────────────┐
                                                       │
E1.S2 (14 task handlers) ──────┐                       │
                                ├──> E1.S5 (health+replay)
E1.S3 (3 comment handlers) ────┘                       │
                                                       │
E1.S4 (register-webhook) ──> E1.S6 (watchdog cron) ───┤
                                                       │
                                                       └──> E1.S7 (logs JSON + load test)
```

**Paralelizável:** S2 e S3 podem rodar em paralelo (Hugo task, Heitor comment). S4 depende de S1 (precisa do pipeline antes de auto-registrar). S6 depende de S4 (watchdog re-registra usando mesmo código).

---

**Próximo passo após E0 completo:** `@sm *create-next-story` no E1.S1.
