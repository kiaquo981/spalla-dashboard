# PO Gate — ClickUp ↔ Spalla Mirror 100% (E2E Sync)

- **Gate ID:** PO-GATE-CLICKUP-MIRROR-2026-05-26
- **Data:** 2026-05-26
- **Validador:** Pax (Balancer) — AIOX Product Owner
- **Artefatos validados:**
  - `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md` (12 seções, 73 RFs/RNFs, 6 fases, 10 ACs, 5 decisões abertas)
  - `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md` (companion técnico)
- **Tipo de projeto:** BROWNFIELD + UI/UX (clone ativo Spalla, schema parcial já em prod, webhook ClickUp parcial em `14-APP-server.py:2846`)
- **Checklist aplicada:** `po-master-checklist.md` (origem `~/case-company/.aiox-core/product/checklists/`) — seções [[BROWNFIELD ONLY]] e [[UI/UX ONLY]] avaliadas, [[GREENFIELD ONLY]] (§1.1) puladas.

---

## Gate Decision: **CONCERNS**

> Liberado COM ressalvas — corrigir issues **HIGH (I-1, I-2, I-3, I-4)** antes de @pm criar épicos. Os MEDIUM (I-5..I-9) podem virar nota nas stories de cada épico afetado.

### Resumo executivo

O PRD é **denso, tecnicamente sólido e bem ancorado no estado atual do repo** — Pax confirma que as referências a tabelas (`god_task_comments`, `god_task_subtasks`, etc), endpoints (`/api/clickup/webhook`, `/api/clickup/import-all`) e arquivos (`14-APP-server.py`, `supabase/migrations/20260323100318_clickup_model.sql`) batem com o código brownfield. SPEC complementa com DDL completa, triggers PG NOTIFY, pipeline anti-loop e DoD. **A jornada do espelho 100% sem deep-link está coerente** com o pedido verbatim do sponsor (registrado na memória do agente).

Não passou direto para PASS por **4 lacunas de disciplina PO** que travam Fase 1: (1) AC-10 mede "rate-limit nunca dispara 429" mas RNF-5 + ClickUpClient SPEC §4.3 já dizem "respeitar 100 req/min com backoff" — o AC mede o **comportamento defensivo** sem garantir que não há **bypass** (push burst do worker pode estourar); (2) PRD §11 declara **5 decisões abertas mas o SPEC §14 já recomenda 5 técnicas opostas em alguns pontos sem que o sponsor (Kaique) tenha congelado** — D-2 (queue PG) e D-4 (folder entidade) inclusive já entram como assumption no DDL do SPEC §2.2, criando contradição com PRD que diz "decisão aberta"; (3) **anti-loop é a maior fonte de risco operacional do projeto** e tem dois mecanismos descritos no SPEC §3.4 (webhook_version + marker em description) sem dizer qual é o oficial — story de Fase 5 ficaria ambígua; (4) **migration em produção com `ALTER TABLE god_tasks ADD COLUMN` (RNF-8 diz "idempotente")** está OK como DDL, mas não há plano de rollback explícito para o caso de o trigger PG NOTIFY de §4.1 começar a empilhar jobs antes do worker subir — fase 5 (push) precisa de feature-flag de ativação que **não está em RF nenhum**.

PRD está pronto para 6 épicos depois de fechar os HIGH. Estimativa 17-23 dias úteis está calibrada para uma execução **sem paralelismo** — com paralelismo F2+F3 pode cair pra 15 dias; sem disciplina pode estourar pra 30+ por causa de F5 (push) que historicamente é onde sync bidirecional naufraga.

---

## Findings por seção do PRD

### §1 Resumo executivo — **OK**
Clareza alta, meta `≤5s webhook / ≤15min reconcile` é tangível. Deep-link como atalho oportunista é coerente com pedido do sponsor. Apenas falta dizer **o que NÃO é meta** aqui (out-of-scope só aparece em §7).

### §2 Contexto e estado atual — **OK + ressalva**
A subseção 2.1 lista artefatos do repo com fidelidade (Pax cruzou com `git status` no spalla-dashboard). 2.2 (gaps) lista 20 itens, mas **mistura camadas** (schema, backend, frontend, segurança) sem dizer qual é bloqueador. Sugestão: marcar com prefixo (S=Schema/B=Backend/F=Front/SEC=Segurança) e cruzar com fases §9 — facilita o @pm.

### §3 Objetivos e métricas — **OK**
8 OBJs + 6 KPIs. Bom. Único alerta: KPI **"Cliques no deep-link/dia: ≤30% do baseline"** sem baseline numérico hoje — vai virar premissa frouxa. Ou medir antes (1 semana de baseline) ou trocar por "operador completa fluxo sem abrir ClickUp em audit semanal" (que já é AC-9, então KPI vira redundante).

### §4 Personas e jornadas — **OK**
4 personas, 4 cenários ponta-a-ponta. Cenário 3 (Spalla cria, ClickUp recebe) é onde anti-loop é exercitado e está descrito direito. **Falta uma jornada para cenário de FALHA visível ao operador** (ex: webhook OK, push falhou 3×, o que ele vê?) — bom para virar RF-72 (indicador) mas precisa narrativa.

### §5 Requisitos funcionais — **CONCERNS** (issues I-2, I-4 abaixo)
73 RFs bem numerados. Mapeamento PRD→SPEC §3.3 cobre 25 eventos com handler nominal. Problemas localizados em D-1..D-5 (ver decisões) e em RF-55 (anti-loop) que descreve mecanismo sem dizer o "oficial".

### §6 Requisitos não-funcionais — **OK + ressalva**
9 RNFs. Falta: **RNF de observabilidade quantitativo** (RNF-6 diz "logs estruturados" — mas qual SLO? p95 latência? % de erro?). SPEC §10 detalha melhor; importar números pro PRD.

### §7 Out-of-scope — **OK**
5 itens explícitos. Bom. Só recomendo adicionar **"Sync entre Spalla e ClickUp para mentorados arquivados"** — comum esquecer e gerar bug em prod.

### §8 Riscos — **OK + ressalva**
8 riscos com probabilidade × impacto × mitigação. Boa qualidade. Falta: **risco de "marker em description" do anti-loop quebrar quando alguém editar manualmente o description no ClickUp** (operador pode apagar o marker e gerar loop). Ver I-3.

### §9 Plano de fases — **CONCERNS** (issue I-4)
6 fases, 17-23 dias. **Fase 1 declara migrations + RLS + backfill** mas não menciona feature flag para Fase 5 (push) — sem flag, no momento que migration de triggers §4.1 do SPEC rodar, o worker precisa estar UP ou jobs vão se acumular sem consumidor. Ver I-4.

### §10 Critérios de aceite — **CONCERNS** (issue I-1)
10 ACs bem formulados, **9 deles binários e mensuráveis**. AC-10 ("rate limit nunca dispara erro 429 — verificável em load test 1k webhooks/min") confunde **direção**: webhook é IN (ClickUp manda pra Spalla, não há 429 do nosso lado pra ClickUp). O 429 acontece em PUSH/RECONCILE (Spalla → ClickUp). Ver I-1.

### §11 Decisões abertas — **CONCERNS** (issue I-2)
5 decisões. Problema crítico: **SPEC §14 já recomenda decisão técnica e o DDL/triggers em SPEC §2 e §4 PRESSUPÕEM aquelas decisões** (`god_clickup_push_jobs` table já existe no DDL = D-2 decidido como queue; `god_folders` table já existe no DDL = D-4 decidido como entidade). Ou (a) sponsor congela e PRD §11 vira "Decisões congeladas: ...", ou (b) PRD/SPEC voltam a ser consistentes (DDL condicional). Sem isso, @pm vai escrever épico em cima de premissa não-aprovada. Ver I-2.

### §12 Stakeholders — **OK**
Sponsor, PO, TL, Dev, Ops, QA — todos nomeados. Mariza como dogfood é boa escolha. Falta: **owner de cada decisão D-1..D-5** (estão preenchidos na tabela §11, OK — retiro a ressalva).

---

## Issues encontrados

| ID | Severidade | Seção | Issue | Sugestão |
|----|------------|-------|-------|----------|
| **I-1** | **HIGH** | PRD §10 (AC-10) + RNF-5 + SPEC §4.3 | AC-10 cita "1k webhooks/min" para validar zero-429, mas 429 do ClickUp ocorre na **direção de saída** (Spalla→ClickUp push/reconcile), não na entrada. Webhook IN não tem rate-limit que nos atinja. AC mede a coisa errada. | Reescrever AC-10 como **dois critérios:** (a) Load test push 1k operações/min via fila → zero 429 retornado ao usuário (worker absorve via backoff); (b) Reconciler full de domingo (50 lists × 200 tasks) completa em ≤5min sem erro 429. Manter RNF-5 inalterado. |
| **I-2** | **HIGH** | PRD §11 ↔ SPEC §2.2/§4.1/§14 | PRD declara D-2 (queue) e D-4 (folder) como abertas. SPEC já materializa as duas com DDL completa (`god_clickup_push_jobs`, `god_folders`). Stories de Fase 1 e Fase 5 vão herdar essas premissas sem aprovação formal. | Sponsor (Kaique) congelar **D-2=Queue PG + LISTEN/NOTIFY** e **D-4=entidade folder** AGORA (Pax concorda com a recomendação do SPEC §14 — ambas são tecnicamente superiores) e PRD §11 vira "Decisões congeladas pré-execução: ...". D-1, D-3, D-5 podem permanecer abertas (não bloqueiam Fase 1). |
| **I-3** | **HIGH** | SPEC §3.4 (Anti-loop) + PRD RF-55 | SPEC descreve **dois mecanismos** de anti-loop (`webhook_version` + marker em description) sem dizer qual é canônico. RF-55 cita só `webhook_version` ou `_skip_push`. Push handler na Fase 5 vai ficar ambíguo. Marker em description é frágil (operador pode editar/apagar). | Escolher **`webhook_version` como anti-loop oficial** (suportado por DDL `god_tasks.webhook_version INT` em §2.1 do SPEC). Eliminar referência a marker em description. Atualizar RF-55 com pseudocódigo claro: "push só dispara se origem não-webhook (verificável via comparação `OLD.webhook_version` vs `NEW.webhook_version` no trigger §4.1 SPEC)". |
| **I-4** | **HIGH** | PRD §9 (fases) + SPEC §11.3 (cutover §7) | SPEC §11.3 menciona "push triggers desabilitados até Fase 5" como cutover, mas **PRD §9 Fase 1 inclui migrations de triggers** (RF-50 fala de "trigger PG ou aplicação"). Se trigger PG entra na Fase 1, sem worker, jobs ficam pendentes e podem dar timeout/lock. | Adicionar **RF-50b**: "Triggers de push criados na Fase 1 com `WHEN (false)` condicional ou feature flag em settings (`PUSH_WORKER_ENABLED=false`). Ativar só na Fase 5 quando worker estiver UP." Ou: mover triggers para Fase 5 inteiramente (Fase 1 só cria estrutura `god_clickup_push_jobs`, trigger fica para depois). |
| I-5 | MEDIUM | PRD §3 (KPI deep-link) | KPI "cliques no deep-link/dia ≤30% baseline" sem baseline registrado. Vira premissa frouxa. | Trocar por: "audit qualitativo semanal: 0 ações operacionais bloqueadas por falta de feature no Spalla" (mensurável binário). Ou medir baseline em 1 semana antes de Fase 6. |
| I-6 | MEDIUM | PRD §5.6 (RF-56) | Retry queue de push: 3 tentativas (1s, 5s, 30s). SPEC §4.2 usa **5 tentativas com backoff exponencial até 600s**. Divergência PRD↔SPEC. | Alinhar pelo SPEC (5 tentativas, exp backoff cap 10min) — mais robusto para rate-limit do ClickUp que pode pedir reset de 60s. Atualizar RF-56. |
| I-7 | MEDIUM | PRD §8 (riscos) | Falta risco: "marker/webhook_version corrompido por edição manual no ClickUp gera loop infinito". | Adicionar risco com mitigação: "circuit breaker — se >50 eventos do mesmo `clickup_task_id` em 5min, pausa push para essa task e alerta admin". |
| I-8 | MEDIUM | PRD §5.8 (frontend) | RF-70 lista o que o drawer renderiza mas não diz **comportamento de erro** (e se anexo download_status='failed'? e se assignee não tem `clickup_user_id` em `spalla_members`?). | Adicionar RF-70b: "Estados de erro renderizados: anexo failed → ícone + botão retry; comment com `mentions` apontando member desconhecido → mostra texto cru; sync indicator vermelho → tooltip mostra última error message de `god_task_activity_log`". |
| I-9 | MEDIUM | PRD §5.4 (RF-32) | Auto-healing "se fail_count >= 5 ou last_event_at > 1h, re-registrar". Sem limite de tentativas → pode entrar em loop de re-registro se ClickUp estiver fora. | Adicionar circuit breaker: "máximo 3 re-registros em 24h; após isso, alertar admin e parar tentativas até reset manual". |
| I-10 | LOW | PRD §7 (out-of-scope) | Faltam: (a) mentorados arquivados; (b) "campos de Comments com markdown rich (negrito/links)" — comum no ClickUp e Spalla pode renderizar como texto plano em fase 1; (c) goals do ClickUp. | Adicionar 3 bullets a §7. |
| I-11 | LOW | SPEC §13 (env vars) | `CLICKUP_TEAM_ID` listado como "novo" mas pode já existir em `os.environ` do server. Verificar antes de pedir setup. | Pax recomenda: @pm/devops fazer grep em `14-APP-server.py` durante Story Fase 2.0 (setup). Não bloqueia PRD. |
| I-12 | LOW | SPEC §11.2 (backfill) | Backfill JOIN por `LOWER(t.responsavel) = LOWER(m.nome_curto)` — name match é frágil (Maria ≠ Maria Silva). 92 mentorados pode ter colisão. | Adicionar SELECT de validação no rollout: contar quantos `god_tasks.responsavel IS NOT NULL` ficam sem `god_task_assignees` row pós-backfill. Tolerância: <5%. |

---

## AC × RF Traceability Check

| AC | Descrição | RFs que satisfazem | Cobertura | Observação |
|----|-----------|---------------------|-----------|------------|
| AC-1 | Comentário ClickUp → Spalla ≤5s sem F5 | RF-24, RF-04, RF-70 (drawer), RF-22 (log), RF-20 (HMAC), RF-21 (dedupe) | **OK** | Long-poll/SSE depende de D-1 (aberta). |
| AC-2 | Anexo ClickUp → Storage + thumb | RF-25, RF-12, RNF-3, RNF-9, RF-70 | **OK** | Pipeline §7 SPEC cobre. |
| AC-3 | Crio task no Spalla → ClickUp ≤5s | RF-50, RF-51, RF-55, RF-56 | **PARCIAL** | Latência ≤5s p95 assume worker LISTEN/NOTIFY (D-2). Se inline, OK; se queue com poll 5s, falha p95 às vezes (worst case 10s). Cuidado. |
| AC-4 | Webhook 404 1h → reconcile salva | RF-40..45, RF-32 (healing) | **OK** | Cron 15min recupera em 4 ciclos = ≤1h, bate. |
| AC-5 | Admin mostra last_event_at <60s | RF-31, RF-73, SPEC §6.2 | **OK** | |
| AC-6 | 100 tasks × 5 comments × 3 anexos em ≤10min | RF-25, RNF-3, ClickUpClient §4.3 | **PARCIAL** | 100×3=300 anexos a baixar; se médio 2MB cada e síncrono ≤5MB, pode estourar 10min. Validar em load test. |
| AC-7 | Custom field criado aparece em god_task_field_* | RF-23 (taskCustomFieldUpdated) | **GAP** | Nenhum RF cobre **criação de custom field DEFINITION**. Hoje RF-23 só captura value updates. Falta evento `customFieldCreated`/`customFieldDefinitionUpdated` ou pull periódico. |
| AC-8 | List nova ClickUp ↔ Spalla ≤5s bidi | RF-27, RF-60..63 | **PARCIAL** | Direção Spalla→ClickUp para criar list não tem RF (RF-50..56 só falam de task/comment/assignee/checklist/tag/dep). |
| AC-9 | Operador completa ciclo sem abrir ClickUp | RF-70..72 + todos os push | **OK** | Depende de Fase 5+6 entregarem juntas. |
| AC-10 | Zero 429 em 1k webhooks/min | RNF-5, ClickUpClient §4.3 | **AC-MAL-FORMADO** | Ver I-1. |

**Cobertura AC×RF: 6 OK / 3 PARCIAL / 1 MAL-FORMADO.**

**Gaps de RF descobertos pela traceability:**
- **G-1** (AC-7): adicionar RF-23b "custom field definition events" ou cron específico para sync de definitions.
- **G-2** (AC-8): adicionar RF a §5.6 para `list.create` push (Spalla → ClickUp) — hoje só tem task/comment/etc.
- **G-3** (AC-3 p95): explicitar em RF-50/RF-56 o modelo de worker (LISTEN/NOTIFY com latência ~100ms vs poll de 5s) para honrar p95 ≤5s.

---

## Decisões abertas — recomendação Pax

| ID | Decisão | Recomendação SPEC §14 | Veredito Pax | Trava Fase 1? |
|----|---------|------------------------|--------------|----------------|
| **D-1** | Long-poll / SSE / WS para frontend live | Long-poll MVP | **CONCORDO.** Long-poll com `?since=ts` é zero-infra, debugável no curl, e Alpine.js do Spalla não precisa de dep nova. Migrar para SSE só se p95 latência apertar. | **NÃO** — só trava Fase 6. |
| **D-2** | Push síncrono vs queue PG NOTIFY | Queue + LISTEN/NOTIFY | **CONCORDO + URGENTE.** É decisão de arquitetura base, e o SPEC §2.2 já criou `god_clickup_push_jobs`. **SIM, trava Fase 1** porque a tabela faz parte das migrations 1.2 e do trigger §4.1. Sponsor precisa congelar antes de @pm criar épico 1. |
| **D-3** | S3 Spalla vs Supabase Storage | Supabase Storage | **CONCORDO.** RLS nativo, signed URLs prontas, mesmo provedor do banco — operacionalmente mais simples. S3 da Spalla é para mídia WhatsApp (contexto diferente). | **NÃO** — trava Fase 3. |
| **D-4** | `god_folders` entidade vs prefixo | Entidade nova | **CONCORDO + URGENTE.** Folder no Allin importa semanticamente (Mentorados, Sistema). Prefixo perde estrutura para queries. SPEC §2.2 já tem DDL completa. **SIM, trava Fase 1** porque está em migrations 1.2. |
| **D-5** | Vercel cron vs Railway scheduler | Cron interno Python (apscheduler) ou Railway nativo | **CONCORDO + nuance.** Vercel cron tem timeout 10s — reconcile de 50 lists não cabe. **Sugestão Pax: apscheduler embarcado no `14-APP-server.py`** (já é container Python long-running) > Railway separado. Menos deploy, mesmo lifecycle. | **NÃO** — trava Fase 4. |

**Travas confirmadas para Fase 1: D-2 e D-4.** Recomendo que Kaique formalize essas duas **antes** de @pm pegar o PRD.

---

## Análise BROWNFIELD — disciplina específica

| Categoria | Status | Comentário |
|-----------|--------|------------|
| Schema existente respeitado? | **OK** | PRD §2.1 lista tabelas que JÁ EXISTEM (`god_task_comments`, `god_task_subtasks`, etc) e §5.1 declara explicitamente ALTERs (RF-01..06) vs CREATEs (RF-10..16). SPEC §2.1/2.2 mantém separação visual. **Brownfield discipline: alta.** |
| Migration risk? | **MEDIO** | `ALTER TABLE god_tasks ADD COLUMN` em tabela com ~milhares de rows (estimar com `SELECT count(*) FROM god_tasks`). Postgres faz add column nullable sem rewrite, OK. Mas `webhook_version INT DEFAULT 0` força rewrite em algumas versões — verificar. RNF-8 cita "idempotente" (`IF NOT EXISTS`) ✓. |
| API compatibility? | **OK** | Endpoint `/api/clickup/webhook` já existe; expansão de eventos é additive, não breaking. Frontend novos endpoints (`/api/tasks/{id}/full`, etc) são adições. |
| Rollback per story? | **GAP** | PRD §8 (riscos) tem mitigações mas **nenhuma story explicita "rollback procedure"**. Recomendo @pm adicionar no DoD por story: "rollback documentado: como desfazer essa story sem perda de dados". Para Fase 1 (migrations), rollback é DROP COLUMN — tem que ser parte da story. |
| Existing user workflow preserved? | **OK** | RF-19 (gap "sem render no front") será resolvido aditivamente. Drawer expandido, indicador novo. Não há remoção de feature. |
| Integration points documented? | **OK** | SPEC §15 (mapa de arquivos) é exemplar. Falta runbook (mencionado mas marcado como `[NEW]` em §15) — bloquear DoD da Fase 6 nele. |

**Confiança brownfield: ALTA, com ressalva nos rollbacks por story.**

---

## Análise de estimativa (17-23 dias úteis)

| Fase | Estimativa PRD | Pax risk-adjusted | Razão |
|------|----------------|--------------------|-------|
| F1 — Foundation (schema+RLS+backfill) | 3-4d | **3-4d** ✓ | Migrations brownfield bem definidas. Backfill `responsavel→assignees` tem risco I-12 (name-match) mas mensurável. |
| F2 — Webhook expansion + segurança | 3-4d | **4-5d** ⚠️ | 25 handlers com fixtures + HMAC + dedupe + auto-register + health = subestimado. Cada handler precisa de fixture real do ClickUp (capturar webhook real ≠ inventar payload). |
| F3 — Anexos + checklist + time + structure | 3-4d | **4-5d** ⚠️ | Anexos com download S3/Storage + jobs assíncronos para >5MB + custom item types (MARCO) é mais complexo que parece. |
| F4 — Reconciliação | 2d | **2-3d** ✓ | Pipeline reusa `apply_task_snapshot` — bem desenhado. |
| F5 — Push bidirecional | 3-4d | **5-7d** 🚨 | **Maior risco.** Anti-loop precisa de testing dedicado (criar→push→webhook volta→assert no-op). PG NOTIFY worker é nova infra para o repo. Triggers em todas as tabelas espelho. Bidirecional é onde sync falha historicamente. |
| F6 — Frontend | 3-5d | **4-6d** ⚠️ | Drawer expandido com 7 abas + admin dashboard + indicador + long-poll polling. Alpine.js vanilla scaling pra esse drawer pode pedir refactor. |
| **Total** | **17-23d** | **22-30d risk-adjusted** | Premissa: sem paralelismo, 1 dev (Heitor). Com Hugo em paralelo a partir de F3, pode voltar para 17-22d. |

**Pax recomenda planejar 4 semanas (20d) como otimista e 6 semanas (30d) como pessimista.** F5 é a fase que define se o projeto vira sucesso ou cilada — alocar dev sênior (Heitor) e budget extra para testes anti-loop.

---

## Pronto pra próximo passo?

**Veredito Pax:**

> **CONCERNS — Liberado COM ressalvas. @pm pode começar a esboçar os 6 épicos em paralelo, mas NÃO deve criar stories de Fase 1 (épico 1) até Kaique congelar D-2 (queue PG) e D-4 (folder entidade) — que estão materializadas no SPEC mas declaradas "abertas" no PRD.**

**Ações de checkpoint antes do @pm criar épico 1:**

1. **Kaique:** congelar **D-2 = Queue PG + LISTEN/NOTIFY** e **D-4 = `god_folders` como entidade** explicitamente no PRD §11 (mudar status para "Congelada — implementação SPEC §2.2/§4.1"). Tempo: 5min.
2. **Orion (aiox-master):** corrigir **I-1** (reescrever AC-10), **I-3** (canonizar `webhook_version` como anti-loop oficial em RF-55, eliminar marker), **I-4** (adicionar RF-50b sobre feature flag de trigger até Fase 5). Tempo: ~30min de edição no PRD.
3. **@pm:** após correções acima, criar 6 épicos (1 por fase) com **rollback procedure** explícito no DoD de cada story.

**Issues MEDIUM (I-5..I-9) podem virar nota nas stories** — @sm/@dev resolvem em context. **LOW (I-10..I-12)** ficam no backlog de polimento.

**Gaps de RF (G-1, G-2, G-3)** descobertos pela traceability AC×RF devem virar novos RFs no PRD antes da Fase 5/6, mas não bloqueiam Fase 1.

---

## Anexo — Resumo da checklist po-master

| # | Categoria | Status | Critical Issues |
|---|-----------|--------|-----------------|
| 1 | Project Setup & Initialization | PASS (brownfield) | — |
| 2 | Infrastructure & Deployment | CONCERNS | I-4 (trigger antes de worker) |
| 3 | External Dependencies & Integrations | PASS | — |
| 4 | UI/UX Considerations | CONCERNS | I-8 (estados de erro frontend) |
| 5 | User/Agent Responsibility | PASS | — |
| 6 | Feature Sequencing & Dependencies | CONCERNS | I-4, I-2 (D-2/D-4 não congelados) |
| 7 | Risk Management (Brownfield) | CONCERNS | I-7 (loop por marker corrompido), rollback per story |
| 8 | MVP Scope Alignment | PASS + ressalva | I-10 (out-of-scope incompleto) |
| 9 | Documentation & Handoff | PASS | Runbook pendente (já em SPEC §15) |
| 10 | Post-MVP Considerations | PASS | — |

**Overall readiness: ~78%** — alta qualidade técnica, gaps são de disciplina PO (congelar decisões + corrigir AC mal-formado + rollback por story), não de substância.

**Go/No-Go: GO com gates (CONCERNS).**

---

*Assinado: Pax (Balancer), AIOX Product Owner — 2026-05-26*
