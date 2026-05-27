# Épico E3 — Reconciliação 15min

- **ID:** EPIC-CLICKUP-MIRROR-E3-2026-05-26
- **Data:** 2026-05-26
- **Autor:** Bob (Strategist) / aiox-pm
- **Status:** Pronto para `@sm *create-next-story` (após E0+E1 completos)
- **Dependências:** **E0 obrigatório** (schema + `apply_task_snapshot` + `ClickUpClient` + `god_clickup_sync_state`) + **E1 obrigatório** (pipeline base + handlers que reconciler reusa via `apply_task_snapshot`)
- **Companion docs:**
  - PRD §5.6 (RF-50..56), §10 (AC-4, AC-10), §11 (D-5) — `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
  - SPEC §5 (algoritmo), §14 (D-5 apscheduler) — `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
  - Gate PO v2 — `docs/gates/PO-GATE-CLICKUP-MIRROR-V2-2026-05-26.md`
- **Iniciativa:** ClickUp → Spalla Mirror 100% (One-Way Passive)

---

## 1. Resumo executivo

Webhook é rápido mas não infalível: deploy quebrado, rede degrada, ClickUp atrasa retry, cron do Railway reinicia. Quando isso acontece, eventos somem. O **reconciler** é o seguro: a cada 15min, ele pergunta ao ClickUp "que tasks mudaram na list X desde a última vez?" e reaplica usando o mesmo `apply_task_snapshot` do webhook + bootstrap. Idempotente, sem duplicar nada.

Adicionalmente, **roda em modo "full" todo domingo às 03:00** — recaptura inclusive custom field DEFINITIONS (não só values), folders/lists que possam ter deletado/renomeado sem evento, e estado completo das views (que não têm evento de criação no ClickUp).

Sem este épico, qualquer hora de webhook caído = dado perdido pra sempre. Com ele, MTTR <15min e cobertura ≥99,5%.

## 2. Escopo

### IN
- Endpoint `POST /api/cron/clickup-reconcile` (auth via `X-Cron-Secret`)
- Cron via `apscheduler` embarcado no backend Python (decisão D-5 do SPEC §14)
- Cadência:
  - **Incremental:** 15min (sempre rodando)
  - **Full mode:** Domingo 03:00 (ignora watermark, recaptura custom field defs + views + estrutura completa)
  - **Sob demanda:** `POST /api/admin/clickup/force-reconcile/{list_id}` (auth admin)
- Algoritmo por list: `clickup.list_tasks(list_id, date_updated_gt=last_synced_at_ms, include_closed=true, subtasks=true)` → para cada task → `apply_task_snapshot(t, source='reconcile')`
- Atualiza `god_clickup_sync_state` por list com max `date_updated` retornado + `events_replayed` + `last_error`
- Token bucket compartilhado com bootstrap (90/min, 10/min reservado pra admin manual)
- Métrica observabilidade: `events_replayed`, `error_count`, `reconcile_runs`, `last_error` em `god_clickup_sync_state.metadata`
- Reconciler ignora eventos <24h se webhook está saudável (otimização RF-55) — full mode só semanal

### OUT
- Frontend (admin dashboard com gráfico de reconcile — E5)
- Reconciler de comments / attachments / time entries individualmente (assume que `apply_task_snapshot` chama sub-fetches quando necessário — decisão técnica fica em story)
- Substituição do reconciler por SSE/WebSocket (D-1 — fica em E5 se latência apertar)

## 3. Pré-requisitos

- **E0 completo** (`apply_task_snapshot`, `ClickUpClient`, `god_clickup_sync_state`)
- **E1 completo** (pipeline base existindo; reconciler é fallback do webhook, então precisa do webhook saudável antes pra medir realmente)
- `CRON_SECRET` em env
- `RECONCILE_INTERVAL_MIN=15` em env
- Decisão D-5 formalizada (Kaique aceita silenciosamente recomendação SPEC: apscheduler embarcado) — não bloqueia mas vale alinhar antes da story 1

## 4. Requisitos funcionais cobertos

**Do PRD v2:**
- RF-50 (cron 15min)
- RF-51 (algoritmo `date_updated_gt`)
- RF-52 (reusa pipeline webhook via `apply_task_snapshot`)
- RF-53 (atualiza `god_clickup_sync_state` por list)
- RF-54 (métricas em `last_error`)
- RF-55 (otimização: <24h só se webhook saudável; full mode semanal)
- RF-56 (token bucket compartilhado)

## 5. Critérios de aceite

### Do PRD §10 cobertos
- **AC-4** — Mato webhook (apontar pra URL 404) por 1h → cron 15min reconcilia tudo sem perda. **Mensurável:** rodar webhook caído 1h, mudar 20 tasks no ClickUp manual, religar → contar quantas chegam via reconcile. Esperado: ≥99% (não 100% porque deleções podem se perder se task volta ao mesmo estado).
- **AC-7** (completa) — Custom field DEFINITION criada no ClickUp aparece em `god_task_field_defs` ≤1 reconcile cycle (15min) em modo full. Valores via webhook (E1) em ≤5s.
- **AC-10** — Load test: 1k tasks atualizadas/min via reconcile sustained 5min, **rate de erro 429 do ClickUp = 0** (token bucket + backoff respeitam limite).

### Específicos do épico
- **AC-E3.1** — `apscheduler` rodando o job `clickup-reconcile-incremental` a cada 15min comprovado via `apscheduler.get_jobs()` ou log de execução.
- **AC-E3.2** — Job `clickup-reconcile-full` agendado pra domingo 03:00 (cron `0 3 * * 0`).
- **AC-E3.3** — `god_clickup_sync_state` atualizado por list com `last_synced_at_ms` igual ao max `date_updated` retornado pelo ClickUp.
- **AC-E3.4** — Endpoint `POST /api/admin/clickup/force-reconcile/{list_id}` rodável manualmente; retorna `{tasks_synced, errors, latency_ms}`.
- **AC-E3.5** — Token bucket compartilhado: rodar bootstrap + reconcile simultâneo → zero 429.
- **AC-E3.6** — Permission to fail: 1 list com erro não bloqueia próxima list; erro registrado em `last_error` mas reconcile continua.
- **AC-E3.7** — Reconciler é idempotente: rodar 2× consecutivas sem nova mudança no ClickUp → segunda run reaplica zero tasks (todas com `date_updated <= last_synced_at_ms`).
- **AC-E3.8** — Full mode (domingo) recaptura `god_task_field_defs` (custom field defs) — verificado em audit semanal.

## 6. Stories sugeridas (4 stories)

| # | Título | Objetivo de 1 linha |
|---|--------|----------------------|
| E3.S1 | Algoritmo reconcile + endpoint cron + métricas | `clickup_reconcile.py` com função `reconcile_all()` + endpoint `/api/cron/clickup-reconcile` |
| E3.S2 | apscheduler embarcado + jobs incremental (15min) + full (domingo 03:00) | Setup do scheduler no startup do backend, registro de 2 jobs |
| E3.S3 | Endpoint admin force-reconcile + replay manual | `POST /api/admin/clickup/force-reconcile/{list_id}` (auth admin) |
| E3.S4 | Load test 1k tasks/min + chaos test (webhook caído 1h) | Validar AC-4 + AC-10 com cenários reais |

## 7. Definition of Done do épico

- [ ] Cron incremental rodando 15min em prod por 7 dias sem erro persistente em mais de 3 lists
- [ ] Cron full rodou 1 domingo com sucesso (logs + sample audit de custom field defs)
- [ ] `god_clickup_sync_state` populado pra todas as `god_lists.clickup_list_id IS NOT NULL`
- [ ] Endpoint `force-reconcile` rodado manualmente em 3 lists diferentes, sem erro
- [ ] Load test AC-10: 1k tasks/min × 5min → zero 429
- [ ] Chaos test AC-4: webhook caído 1h → reconcile cobre ≥99% das mudanças
- [ ] Token bucket validado: bootstrap + reconcile simultâneo via dry-run → zero 429
- [ ] Logs JSON estruturados em todos os reconcile runs
- [ ] Rollback procedure documentado (§9)
- [ ] Decisão D-5 (apscheduler embarcado) formalizada no PRD §11 OU documentada como "aceita silenciosamente, ver SPEC §14"

## 8. Riscos específicos

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| apscheduler não dispara após restart do Railway (job perdido em memória) | Média | Médio | Persistência via `SQLAlchemyJobStore` apontando pro Supabase; tabela `apscheduler_jobs` |
| Reconcile full domingo coincide com bootstrap manual → contenção bucket | Baixa | Médio | Lock global no `god_clickup_sync_state(scope='global', scope_id='bootstrap')`: se ativo, full mode espera próxima janela |
| ClickUp `date_updated_gt` não retorna tasks deletadas | Confirmado | Médio | Aceita: `taskDeleted` chega via webhook (E1); reconcile não detecta deleções, mas archive lifecycle resolve no full mode (audita `tasks` que sumiram) |
| Watermark `last_synced_at_ms` corrompido (regridido) → reaplica tasks já espelhadas | Baixa | Baixo | `apply_task_snapshot` é idempotente; reaplica é no-op |
| Reconcile demora >15min por list (>5k tasks) → próximo cycle empilha | Baixa | Médio | Lock per-list: se reconcile anterior ainda rodando, pula próximo ciclo daquela list; log warning |
| Token bucket esgota durante reconcile e bootstrap rodam juntos | Média | Médio | Reserva 10/min pra admin; reconcile vê bucket vazio → backoff exponencial automático |
| Domingo 03:00 coincide com janela de manutenção do Supabase | Baixa | Baixo | Configurável via env `RECONCILE_FULL_CRON='0 3 * * 0'` |
| Reconcile detecta `god_lists.clickup_list_id` órfão (list deletada) | Média | Baixo | Tenta GET → 404 → marca `god_lists.ativo=false` + log; não bloqueia outras lists |

## 9. Rollback procedure

**Se cron incremental gera erros em massa:**
1. Desativar via `apscheduler.remove_job('clickup-reconcile-incremental')`.
2. Webhook (E1) continua funcionando — sistema fica degradado mas não quebrado.
3. Investigar erros em `god_clickup_sync_state.last_error`; ajustar e re-habilitar.

**Se token bucket compartilhado quebra:**
1. Feature flag `RECONCILE_RESPECTS_BUCKET=false` (default true) → reconcile ignora bucket temporariamente. Risco de 429, mas backoff exponencial absorve.
2. Investigar bucket: validar implementação compartilhada com bootstrap.

**Se full mode (domingo) trava o backend:**
1. `RECONCILE_FULL_ENABLED=false` em env → pula próxima execução.
2. Rodar full manual fora de horário via `force-reconcile` por list (sem bloquear).

**Se `apply_task_snapshot` quebra em produção devido a payload novo do ClickUp:**
1. Permission to fail: a função já captura exception por task; marca `outcome='error'` em activity_log mas continua.
2. Reconcile pula tasks problemáticas; sample audit identifica padrões; patch direcionado.

**Se watermark fica preso (não avança):**
1. `UPDATE god_clickup_sync_state SET last_synced_at_ms = 0 WHERE scope='list' AND scope_id=...` → força full resync da list.
2. Cuidado: reseta tudo, próximo reconcile vai puxar muitas tasks (pode estourar bucket). Fazer em janela calma.

**Sinal de "rollback necessário":**
- Erros em >50% das lists em 2 ciclos seguidos
- Bucket exausto persistentemente (logs de backoff em todo run)
- `god_clickup_sync_state.last_run_at` parado >1h (cron não dispara)

## 10. Issues do gate PO v2 endereçados

- Sem issues específicos pra este épico além da formalização de D-5 (decisão de scheduler).
- Indiretamente cobre AC-7 (G-1 v1 resolvido): full mode semanal recaptura custom field defs.

## 11. Estimativa

| Cenário | Dias úteis |
|---------|------------|
| Low (apscheduler simples, reconcile direto reusa `apply_task_snapshot`) | **1** |
| Likely (1 ajuste em job persistence, 1 round de load test) | **1.5** |
| High (apscheduler quebra com Railway restart, token bucket racy) | **2** |

Risk-adjusted Pax: 1-2d ✓.

## 12. Sequenciamento

```
E3.S1 (algoritmo + endpoint cron) ──┐
                                     │
                                     ├──> E3.S3 (force-reconcile admin)
                                     │
E3.S2 (apscheduler + 2 jobs) ───────┤
                                     │
                                     └──> E3.S4 (load + chaos test)
```

**Paralelizável:** S1 (lógica) e S2 (scheduler) podem rodar em paralelo se 2 devs. S4 é último (depende de tudo).

---

**Próximo passo após E1 completo:** `@sm *create-next-story` no E3.S1.
