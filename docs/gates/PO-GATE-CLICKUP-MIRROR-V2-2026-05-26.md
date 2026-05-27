# PO Gate v2 — ClickUp → Spalla Mirror 100% (One-Way Passive)

- **Gate ID:** PO-GATE-CLICKUP-MIRROR-V2-2026-05-26
- **Data:** 2026-05-26
- **Validador:** Pax (Balancer) — AIOX Product Owner
- **Rodada:** 2ª (v2) — após decisão Kaique de remover push Spalla → ClickUp
- **Gate anterior:** `docs/gates/PO-GATE-CLICKUP-MIRROR-2026-05-26.md` (v1, CONCERNS com 4 HIGH + 3 gaps de RF)
- **Artefatos validados:**
  - `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md` v2 (12 seções, ~76 RFs, 12 ACs, 6 decisões — 3 fechadas + 3 abertas)
  - `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md` v2 (16 seções, DDL one-way, bootstrap §4 novo, anti-loop §3.3 removido, push removido)
  - `docs/legacy/create-milestone-pause.md` (decision-record do push pausado)
- **Tipo:** BROWNFIELD + READ-ONLY UI (clone ativo, schema parcial em prod, webhook ClickUp parcial em `14-APP-server.py`)
- **Checklist aplicada:** `po-master-checklist.md` — seções [[BROWNFIELD ONLY]] sim, [[UI/UX ONLY]] (drawer read-only) sim, [[GREENFIELD]] não.

---

## Gate Decision v2: **PASS — com 2 issues MEDIUM (não-bloqueantes) + 3 LOW**

> **Liberado pra @pm criar 6 épicos (Fase 0..5).** Não há HIGH; gaps v1 (I-1..I-4 + G-1..G-3) caíram todos. Issues novos descobertos são tratáveis dentro das stories de cada épico, não bloqueiam abertura de épicos.

### Resumo executivo

O v2 é **substancialmente mais limpo** que o v1. O corte do push (Spalla → ClickUp) eliminou as 4 fontes principais de risco da v1: AC mal-formado, contradição PRD↔SPEC sobre `god_clickup_push_jobs`, ambiguidade de anti-loop e ordem de migrations vs worker. Em troca, entrou um vetor novo (bootstrap inicial) com risco controlado: é one-shot, idempotente, dry-run primeiro, janela de manutenção declarada (D-6 recomendação SPEC), e reusa o mesmo `apply_task_snapshot` que webhook e reconcile — o que dá consistência arquitetural alta.

A disciplina brownfield melhorou: PRD §2.1 confirma tabelas existentes (`god_task_comments`, `god_task_subtasks`, `god_task_field_defs/values`, `god_task_checklist`, `god_task_dependencies`, `god_task_tags`) e a expansão em §5.1 (RF-01..06) é só ALTER aditivo. Gaps de schema declarados (RF-10..17) foram **confirmados como ausentes via grep** em `supabase/migrations/` e `sql/migrations/` — zero hit pra `god_folders`, `god_task_assignees`, `god_task_attachments`, `god_task_time_entries`, `god_task_activity_log`, `god_clickup_webhooks`, `god_clickup_sync_state`. Único alerta de **nome**: existe arquivo `sql/migrations/08-SQL-god-views-v2.sql` que cria **views SQL** (postgres view objects), não a tabela `god_views` proposta pela RF-17 — não há colisão de DDL real (uma é `CREATE TABLE`, outra é `CREATE VIEW`), mas o nome pode confundir dev novo lendo o repo. Anotado como I-13 (LOW).

A estimativa 14-20 dias úteis é **calibrada e realista pra v2** (sem push) — Pax confirma. Comparado com v1 risk-adjusted (22-30d), o corte de Fase 5 (push) economiza ~7-10 dias de trabalho mais arriscado do escopo todo. Bootstrap inicial absorve ~3-4d que antes estavam diluídos em "import-all manual" — net positivo.

Decisões abertas restantes (D-1, D-5, D-6) **não travam nenhuma fase inicial**: D-1 só impacta Fase 5 (frontend long-poll), D-5 só Fase 3 (cron scheduler), D-6 só Fase 0 (cutover window). SPEC §14 já dá recomendação pra todas — Kaique pode formalizar quando chegar a fase ou aceitar a recomendação do SPEC silenciosamente.

---

## Comparação v1 → v2

### O que melhorou
- **Escopo cortou ~30%** (push fora) — menos surface area, menos risco.
- **Contradições PRD↔SPEC eliminadas** (D-2/D-4 fechadas formalmente em ambos).
- **Anti-loop não-aplicável** (sem push, sem loop) — SPEC §3.3 declara explicitamente.
- **Bootstrap inicial** transforma "Spalla começa vazio e popula com webhook" em "Spalla nasce espelho 100%" — operacionalmente muito superior pra dogfood da Mariza.
- **Legacy formalizado**: `docs/legacy/create-milestone-pause.md` é exemplar pra brownfield discipline (preserva código, documenta razão, dá receita de reativação, label GitHub `wontfix-by-design`).
- **Custom field DEFINITION** agora coberto (RF-22 bootstrap + RF-33 `taskCustomFieldUpdated` + RF-55 full mode semanal) — G-1 v1 resolvido.
- **Push de `list.create`** não é mais necessário (G-2 v1 resolvido por escopo).
- **Worker LISTEN/NOTIFY** removido (G-3 v1 resolvido por escopo) — frontend long-poll basta.

### O que ainda preocupa (não-bloqueante)
- **Bootstrap não-bloqueante vs webhook IN** durante janela de cutover — D-6 recomenda janela manutenção, mas SPEC §11.3 etapa 4 diz "deploy webhook handler novo" só **depois** do bootstrap. Se webhook chegar **durante** bootstrap (alguém edita ClickUp enquanto bootstrap roda 2h), pode haver race: bootstrap insere task X com `webhook_version=0`, webhook IN simultâneo insere task X também → conflict por `clickup_task_id` UNIQUE, mas qual `webhook_version` sobrevive? Tratável com `ON CONFLICT DO UPDATE` baseado em `date_updated` mais recente. **Issue I-13 abaixo.**
- **`views.config` JSONB sem schema validado** (RF-17 SPEC §2.2) — filtros do ClickUp são estrutura aninhada complexa; v1 só lista views, mas se Fase 2 (render visual) precisar dos filtros, vai descobrir bugs de parsing. OK pra v1 do feature, **issue I-14 LOW**.
- **Frontend sidebar Space → Folder → List em workspace com 50+ lists**: sem virtualização declarada em RF-72. Pra um admin que tem 4 spaces + 12 folders + 54 lists, render direto em DOM Alpine.js pode pesar. **Issue I-15 LOW**.
- **AC-12 do PRD ("legacy endpoint retorna 410") não tem teste automatizado declarado** — SPEC §12 (testes) não menciona. Bom adicionar teste de regressão: `LEGACY_CREATE_MILESTONE=false` (default) → POST endpoint → assert 410. **Issue I-16 MEDIUM** (não bloqueia mas vale pra DoD da Fase 4).

### Issues v1 confirmadamente resolvidos
| ID v1 | Issue v1 | Status v2 |
|---|---|---|
| **I-1** | AC-10 medindo 429 errado (mediam webhook IN, mas 429 acontecia em push OUT) | **RESOLVIDO** — AC-10 v2 reescrito: "load test 1k tasks atualizadas/min via **reconcile** sustained 5min, **rate de erro 429 do ClickUp = 0** (token bucket + backoff respeitam limite)". Mede o consumidor correto (reconcile + bootstrap), que é o único OUT em v2. |
| **I-2** | D-2 (queue) + D-4 (folder) abertas no PRD mas materializadas no DDL do SPEC | **RESOLVIDO** — D-2 fechada como N/A (sem push); D-4 fechada como entidade (PRD §11 + SPEC §14 alinhados). |
| **I-3** | Anti-loop ambíguo (dois mecanismos no SPEC v1) | **RESOLVIDO** — SPEC §3.3 v2: *"Anti-loop não é necessário — Spalla não escreve no ClickUp"*. `webhook_version` permanece como contador audit (RF-01 + SPEC §2.1) sem semântica de anti-loop. |
| **I-4** | Push triggers Fase 1 sem worker até Fase 5 | **RESOLVIDO** — push removido inteiro; SPEC §11.1 lista 5 migrations, **nenhuma é de triggers PG NOTIFY**. SPEC §2.2 nota explícita: *"`god_clickup_push_jobs` da v1 do SPEC NÃO é criada"*. |
| **G-1** | Custom field DEFINITION não coberta | **RESOLVIDO** — RF-22 (bootstrap captura defs em loop por list) + RF-33 (`taskCustomFieldUpdated` webhook) + RF-55 (reconcile full mode semanal recaptura defs). AC-7 v2 mede exatamente esse fluxo. |
| **G-2** | Push de `list.create` | **RESOLVIDO** — out-of-scope (RF-60). Direção invertida: ClickUp cria list → webhook `listCreated` (RF-37) → Spalla espelha. |
| **G-3** | Modelo de worker LISTEN/NOTIFY com latência declarada | **RESOLVIDO** — sem push, sem worker. Frontend usa long-poll (D-1 recomendação SPEC §14), latência objetivo ≤5s p95 mensurada via webhook IN → DB → long-poll cycle. |

### Issues v2 NOVOS descobertos
| ID | Severidade | Resumo |
|----|-----------|--------|
| I-13 | MEDIUM | Race condition bootstrap vs webhook IN durante cutover sem solução de conflict explícita |
| I-14 | LOW | `god_views.config JSONB` sem schema/validation — bugs latentes pra Fase 2 (render visual) |
| I-15 | LOW | Sidebar Space→Folder→List sem virtualização declarada — risco UX em workspace 50+ lists |
| I-16 | MEDIUM | AC-12 (legacy 410) sem teste automatizado declarado em SPEC §12 — regressão silenciosa possível |
| I-17 | LOW | Bootstrap RF-23 enfileira anexos mas worker `clickup-attachment-worker` (SPEC §1 menciona) não tem RF próprio nem cadência declarada além de "1min" no diagrama — formalizar |

Nenhum HIGH novo.

---

## Findings por seção (só seções com mudança ou issue nova)

### §1 Resumo executivo (v2) — **OK**
Quote em §1 *"Push Spalla → ClickUp (criar/editar/comentar) está fora do escopo"* e linkagem com `docs/legacy/create-milestone-pause.md` é exemplar. Frase *"Spalla começa como espelho completo no dia 1, não 'do dia 1 pra frente'"* é a tese do bootstrap — vende o porquê do esforço de Fase 0.

### §2.1/§2.2 Contexto e gaps — **OK + nota**
Lista de tabelas existentes verificada via grep em ambos `supabase/migrations/` e `sql/migrations/`. Confirmado:
- **Existem:** `god_task_subtasks`, `god_task_checklist`, `god_task_comments`, `god_task_handoffs`, `god_task_dependencies`, `god_task_tags`, `god_task_tag_relations`, `god_task_field_defs`, `god_task_field_values`, `god_task_templates`, `god_task_notifications`.
- **Ausentes** (todos os RF-10..17 confirmados via grep zero-hit): `god_folders`, `god_views` (como tabela; existe `god_views` como **PostgreSQL views** em `sql/migrations/08-SQL-god-views-v2.sql` — **ATENÇÃO colisão de nome**, ver I-13b abaixo), `god_task_assignees`, `god_task_attachments`, `god_task_time_entries`, `god_task_activity_log`, `god_clickup_webhooks`, `god_clickup_sync_state`, `god_clickup_push_jobs` (não criar — confirmado).

**Nota de colisão de nome (não bloqueante):** O arquivo `sql/migrations/08-SQL-god-views-v2.sql` declara objetos `CREATE VIEW vw_*` (PostgreSQL views auxiliares do Spalla, ex: `vw_ds_pipeline`), NÃO uma tabela `god_views`. A nova `god_views` (RF-17) é tabela física de espelho das **views do ClickUp** (board/calendar/gantt/etc). DDL é `CREATE TABLE god_views`, então não há conflito real, mas o termo "god_views" é overloaded. Recomendo SPEC §15 ou comentário em migration novo deixar claro: *"god_views (tabela) ≠ os arquivos sql/migrations/08-SQL-god-views-v2.sql que são CREATE VIEW vw_*"*.

### §3 Objetivos e KPIs — **OK**
8 OBJs + 7 KPIs. KPI "Cliques no deep-link/dia: ≥90% são `✏️ Editar`, <10% são `fui pra ler`" é mais bem formulado que v1 (que pedia baseline). Aqui o split (intencional vs forçado) é capturável só em telemetria do botão — RF-71 garante que o botão único é "✏️ Editar no ClickUp", então 100% dos cliques pós-Fase 5 são "Editar" por construção. Métrica vira binário "drawer não tem fallback de leitura forçado". OK.

### §4 Personas e jornadas — **OK**
Cenário 0 (Bootstrap) é novidade boa. Cenário 5 (anti-jornada) explicita o NÃO-comportamento — ótimo pra dev não confundir. Falta cenário de falha do **bootstrap** (rate limit estourou no meio, 60% completo) — sugiro 1 bullet a mais sobre retomada (RF-24 idempotente garante, mas operacionalmente como o admin sabe "continuar"?). Não bloqueia.

### §5 Requisitos funcionais — **OK** (~76 RFs)
Numeração coerente. Quebra por subseção (5.1 schema extends, 5.2 schema new, 5.3 bootstrap, 5.4 webhook, 5.5 register/health, 5.6 reconcile, 5.7 out-of-scope, 5.8 frontend) facilita criação de épicos. RF-60..65 (out-of-scope explícito sobre push + legacy) é exemplar — vira "Definition of NOT Done" implícito. Issue I-17 sobre worker de anexo.

### §9 Plano de fases — **OK**
6 fases (0..5), 14-20 dias úteis. Pax risk-adjusted:

| Fase | Estimativa PRD | Pax risk-adjusted | Razão |
|------|----------------|--------------------|-------|
| F0 — Schema + bootstrap | 3-4d | **3-4d** ✓ | Bootstrap idempotente bem desenhado; backfill responsavel→assignees tem risco de name-match (era I-12 v1, ainda válido) |
| F1 — Webhook + HMAC + 25 eventos | 3-4d | **4-5d** ⚠ | 25 handlers + fixtures reais + HMAC + dedupe + auto-register + health. Risco principal: pegar webhook real do ClickUp pra fixture (não inventar) |
| F2 — Anexos + checklist + time + views | 3-4d | **4-5d** ⚠ | Anexos com download Storage + worker async + views bootstrap |
| F3 — Reconcile | 1-2d | **1-2d** ✓ | Pipeline reusa `apply_task_snapshot` (consistência alta) |
| F4 — Legacy | 1d | **JÁ FEITO** ✓ | Doc criada + flags definidas + issue #713 |
| F5 — Frontend read-only ampliado | 3-5d | **4-6d** ⚠ | Drawer 7 abas + sidebar tree + /views + /admin + long-poll + indicador. Risco I-15 (virtualização sidebar). |
| **Total** | **14-20d** | **17-23d risk-adjusted** | F4 já feito desconta 1d. Sem paralelismo. Com Hugo+Heitor paralelo F1+F2: pode voltar pra 14-18d. |

Pax recomenda **planejar 4 semanas (20d) como mediana, 5 semanas (25d) como pessimista**. Sem push, sem worker LISTEN/NOTIFY, sem triggers — o terreno é muito mais previsível que v1.

### §10 Critérios de aceite — **OK** (12 ACs)
AC-10 v2 reescrito corrige I-1 da v1 (mede reconcile/bootstrap, não webhook IN). AC-12 novo (legacy 410) é importante mas falta teste declarado (I-16). AC-7 (custom field DEFINITION ≤1 reconcile cycle) cobre G-1 da v1. AC-11 (página /views) cobre RF-73. Todos os 12 ACs mensuráveis e binários (ou com SLO numérico claro).

### §11 Decisões abertas — **OK**
3 fechadas (D-2 n/a, D-3 Supabase Storage, D-4 entidade) + 3 abertas (D-1, D-5, D-6). Status correto pós-v1.

### SPEC §3.3 — **OK**
"Anti-loop não é necessário — Spalla não escreve no ClickUp" — frase canônica que fecha I-3 v1 cirurgicamente.

### SPEC §4 (Bootstrap) — **OK + nota**
Pipeline em 9 etapas ordenadas. `apply_task_snapshot` compartilhada com webhook + reconcile é decisão arquitetural sólida. Dry-run retorna JSON com contagens previstas (RF-25) — Mariza/admin valida ANTES de rodar 2h. Issue I-13 (race com webhook IN durante cutover).

### SPEC §11.3 (Cutover) — **OK**
Sequência: deploy schema → dry-run → bootstrap real em janela → deploy webhook → auto-register → frontend opt-in flag → Fase 4 legacy → 7d dogfood. Cutover ordem correta. Único alerta: passo 4 ("deploy webhook handler novo") deveria explicitar **pausar webhook OUT do ClickUp durante o bootstrap** (i.e., só registrar webhook NO ClickUp depois do bootstrap terminar, RF-28 já garante isso na verdade — *"Ao terminar bootstrap com sucesso, dispara auto-registro do webhook"*). Resolve I-13 parcialmente — o webhook não é registrado durante bootstrap, então não chega evento. Single source de eventos durante bootstrap = bootstrap. Pós-bootstrap, webhook entra e reconcile vira fallback. **I-13 reduz de MEDIUM → LOW** pelo design de RF-28.

### Legacy doc — **OK**
`docs/legacy/create-milestone-pause.md` é template-quality pra brownfield. §6 (como reativar) com checklist em 4 etapas + comando curl de teste é exatamente o que o Gobbi precisa quando voltar. §8 (histórico de decisões) com 3 linhas (criar / pausar / reativar quando ocorrer) é a melhor prática que vi nos repos do ecossistema.

---

## Issues encontrados v2

| ID | Severidade | Seção | Issue | Sugestão |
|----|------------|-------|-------|----------|
| **I-13** | LOW (era MEDIUM, reduzido por RF-28) | SPEC §4.2 + §11.3 | Race teórica: durante bootstrap rodando (2h), se webhook estivesse registrado, eventos chegariam concorrentes. RF-28 mitiga (webhook só registra **depois** do bootstrap), mas SPEC §11.3 etapa 4 diz "deploy webhook handler novo" no passo 4 (antes de re-registrar no 5). Se já houver webhook ANTIGO ativo apontando pro endpoint, ele continua disparando durante bootstrap. | SPEC §11.3 adicionar passo 1.5: "Desativar webhook antigo no ClickUp via `clickup.delete_webhook(old_id)` ANTES de iniciar bootstrap. Re-registrar (passo 5) cria webhook novo com lista completa." Single-source garantido. |
| **I-13b** | LOW | SPEC §2.2 + repo legacy | Nome `god_views` (tabela nova) colide visualmente com objetos `vw_*` criados em `sql/migrations/08-SQL-god-views-v2.sql` (que são PostgreSQL views, não tabela). DDL não conflita mas dev novo lendo "god_views" pode confundir. | Adicionar comentário em migration nova: `-- god_views (tabela física que espelha Views do ClickUp — board/calendar/gantt). NÃO confundir com sql/migrations/08-SQL-god-views-v2.sql que cria PostgreSQL VIEWS auxiliares vw_*`. |
| **I-14** | LOW | SPEC §2.2 RF-17 | `god_views.config JSONB` sem schema declarado. Fase 1 só lista, mas Fase 2 (render visual) vai descobrir quais campos do JSON são confiáveis. | Coletar 1 sample real de cada tipo (list/board/calendar/gantt/etc) durante bootstrap dry-run e documentar shapes em comentário SQL. Não bloqueia v1. |
| **I-15** | LOW | RF-72 frontend | Sidebar Space→Folder→List sem virtualização. Workspace Allin tem ~50 lists (PRD §8 risco). Alpine.js DOM puro pode pesar. | Adicionar nota RF-72: "Se workspace tem >30 lists totais, implementar lazy-expand por folder (não renderizar lists até folder ser aberto)". Pode virar story de Fase 5. |
| **I-16** | MEDIUM | AC-12 + SPEC §12 | Teste de regressão do endpoint legacy retornando 410 não está em SPEC §12 (testes). Risco: alguém futuro religa `LEGACY_CREATE_MILESTONE=true` em prod sem perceber default mudou. | Adicionar em SPEC §12.1 (Unit): "Test `test_create_milestone_returns_410_when_flag_false()` — POST com flag default → 410 + header `X-Spalla-Hint`". DoD Fase 4 inclui esse teste. |
| **I-17** | LOW | SPEC §1 (diagrama) + RF-23 | Worker `/api/cron/clickup-attachment-worker` (1min) aparece no diagrama §1 mas não tem RF próprio. Cadência 1min e parallelism 10 vêm só de SPEC §7. Promover a RF formal. | Adicionar RF-29: "Cron `clickup-attachment-worker` rodando a cada 1min, 10 paralelos máx, processa `god_task_attachments WHERE download_status='pending'`, timeout 30s/anexo, marca `too_large` se >100MB". |
| **I-18 (carryover de v1 I-12)** | LOW | SPEC §11.2 backfill | `LOWER(t.responsavel) = LOWER(m.nome_curto)` name-match frágil (Maria ≠ Maria Silva). 92 mentorados pode ter colisões. | Manter recomendação v1: SELECT de validação no rollout: contar `god_tasks.responsavel IS NOT NULL` sem `god_task_assignees` row pós-backfill. Tolerância <5%. Tasks órfãs ficam com `responsavel TEXT` válido (não quebra UX) até dev mapear manualmente. |

**Nenhum HIGH.** I-16 é o único MEDIUM e é DoD-friendly (cabe na story de Fase 4).

---

## AC × RF traceability (recheck v2)

12 ACs contra ~76 RFs:

| AC | Descrição | RFs que satisfazem | Cobertura | Observação |
|----|-----------|---------------------|-----------|------------|
| AC-1 | Comento no ClickUp → vejo no Spalla ≤5s sem F5 | RF-34, RF-04, RF-70, RF-76 (long-poll), RF-30 (HMAC), RF-31 (dedupe) | **OK** | Long-poll D-1 (aberta mas recomendação SPEC §14 já é long-poll). |
| AC-2 | Anexo no ClickUp → Storage + thumb | RF-35, RF-12, RF-70, RNF-10, SPEC §7 | **OK** | Pipeline §7 cobre síncrono <5MB + async worker. |
| AC-3 | Crio task no ClickUp → vejo ≤5s na list correta (Space→Folder→List) | RF-33 (`taskCreated`), RF-38 (resolve list/folder/space), RF-72 (sidebar tree) | **OK** | |
| AC-4 | Mato webhook 1h → cron 15min reconcilia tudo | RF-50..56, RF-41..43 (auto-healing) | **OK** | 4 ciclos = ≤1h, bate. |
| AC-5 | Admin mostra last_event_at <60s saudável | RF-41, RF-75, SPEC §6.2 | **OK** | |
| AC-6 | Bootstrap inicial workspace Allin em ≤2h sem erro | RF-20..28, RNF-3, SPEC §4 | **OK** | RF-25 dry-run pré-valida; RNF-3 ≤2h. |
| AC-7 | Custom field DEFINITION ≤1 reconcile cycle (15min) + values ≤5s via webhook | RF-22 (bootstrap defs), RF-33 (`taskCustomFieldUpdated`), RF-55 (full mode semanal) | **OK** | G-1 v1 resolvido. |
| AC-8 | List/Folder/Space novo no ClickUp ≤5s no Spalla sidebar | RF-37 (eventos estrutura), RF-72 (sidebar tree) | **OK** | Direção única (ClickUp → Spalla), sem complicação bidi v1. |
| AC-9 | Operador completa fluxo de **leitura** 1 dia sem abrir ClickUp | RF-70..76 + todos os handlers de webhook | **OK** | Dogfood semana 1 valida. |
| AC-10 | Load test 1k tasks/min via reconcile sustained 5min, **zero 429** | RNF-6 (token bucket 90/min), RF-27, RF-56 (bucket compartilhado bootstrap+reconcile), SPEC §1 (ClickUpClient) | **OK** | I-1 v1 resolvido — mede o consumidor correto. |
| AC-11 | /views lista todas as views Allin com tipo + link "Abrir no ClickUp" | RF-17 (tabela), RF-73 (página), bootstrap §4.2 etapa 4 | **OK** | v1 não renderiza visual, só lista — alinhado com out-of-scope §7. |
| AC-12 | Endpoint legacy `create-milestone` com flag default false retorna 410 + hint | RF-61, RF-64, RF-65, doc legacy | **PARCIAL** | Falta teste automatizado (I-16). Comportamento implementável trivialmente; risco é regressão silenciosa. |

**Cobertura: 11 OK + 1 PARCIAL (I-16 medium).** Comparado com v1 (6 OK + 3 PARCIAL + 1 MAL-FORMADO), v2 é significativamente mais bem coberto.

**RFs órfãos (não casam com nenhum AC):** RF-39 (`taskDeleted` → archived=true), RF-62 (cron Calendar disabled), RF-63 (endpoint push removido), RF-74 (indicador sync por task). Não é problema — são requisitos sem AC observável direto (defensivos / opcionais / cosméticos). Vale @pm puxar pra DoD de cada épico mas não bloqueia.

---

## Decisões abertas restantes

| ID | Decisão | Status | Trava qual fase | Recomendação Pax |
|----|---------|--------|------------------|-------------------|
| **D-1** | Long-poll, SSE ou WebSocket pro live update? | aberta | Fase 5 | **CONCORDO com SPEC §14: Long-poll.** Zero infra nova, curl-debuggable, Alpine.js do Spalla sem dep nova. Migrar pra SSE só se p95 latência apertar pós-MVP. **Não trava Fase 0/1.** |
| **D-5** | Reconciler em Vercel cron, Railway worker ou apscheduler? | aberta | Fase 3 | **CONCORDO com SPEC §14: apscheduler embarcado no backend Python.** Mesmo container, mesmo lifecycle, mesmo deploy. Vercel cron timeout 10s não cobre reconcile de 50 lists. Railway worker separado = overhead operacional desnecessário. **Não trava Fase 0/1/2.** |
| **D-6** | Bootstrap em janela manutenção ou paralelo com operação? | aberta | Fase 0 | **CONCORDO com SPEC §14: Janela de manutenção.** Mesmo com RF-28 (webhook registra depois) garantindo single-source de eventos durante bootstrap, operadores acessando Spalla durante bootstrap veriam estado parcial (50% das tasks renderizadas, sidebar quebrada). Janela 2-3h em fim de semana ou final de expediente resolve UX. **Trava só o timing de Fase 0**, não a abertura do épico — @pm pode criar épico com placeholder "agendar com Mariza". |

Nenhuma das 3 decisões restantes bloqueia abertura de **nenhum épico**. Kaique pode formalizar D-1, D-5, D-6 silenciosamente aceitando recomendação SPEC §14, ou explicitar quando chegar cada fase.

---

## Análise BROWNFIELD v2

| Categoria | v1 | v2 | Comentário |
|-----------|----|----|------------|
| Schema existente respeitado | OK | **OK** | Verificado via grep: 11 tabelas god_task_* já existem; 8 RF-10..17 confirmadas ausentes. |
| Migration risk | MEDIO | **BAIXO** | Sem triggers PG NOTIFY (push removido). Só ALTERs aditivos (RF-01..06) + CREATE TABLE IF NOT EXISTS (RF-10..17). RNF-9 declara idempotente. |
| API compatibility | OK | **OK** | Webhook endpoint expansão additive. Endpoints `/api/tasks/{id}/full`, `/api/structure/tree`, `/api/views`, `/api/admin/clickup/*` são novos. Endpoint push removido (404 padrão) — mas SPEC §8.3 declara, e RF-63 explicita. |
| Rollback per story | GAP | **GAP carryover** | Sem rollback procedure explícito por story. @pm deve adicionar no DoD. Para Fase 0 (migrations), rollback = DROP COLUMN/DROP TABLE — story DoD obrigatório. |
| Existing user workflow preserved | OK | **OK** | Drawer expande aditivamente; sidebar nova; endpoints antigos preservados (com flag legacy). |
| Integration points documented | OK | **OK + melhor** | SPEC §15 (mapa de arquivos) + `docs/legacy/create-milestone-pause.md` exemplar. Runbook RUNBOOK-CLICKUP-MIRROR.md listado como [NEW] em §15. |
| Legacy clarity | n/a | **EXCELENTE** | 3 ações de legacy (create-milestone 410, cron disabled, push endpoint removed) totalmente claras: SPEC §8.3 tabela explícita + RF-61..65 + doc legacy + issue #713 GitHub. Dev pega sem ambiguidade. |

**Confiança brownfield v2: ALTA.** Único gap real é "rollback per story" — disciplina de DoD do @pm, não substância do PRD.

---

## Pronto pra próximo passo?

**Veredito Pax:**

> **PASS — Liberado pra @pm criar 6 épicos (Fase 0..5).**

**Ações antes de @pm pegar:**

Nenhuma bloqueante. Tudo abaixo é "nice-to-have" que pode acontecer durante criação dos épicos:

1. **Kaique (opcional, 2min):** formalizar D-1=long-poll / D-5=apscheduler / D-6=janela manutenção no PRD §11 OU aceitar silenciosamente recomendação SPEC §14. Não bloqueia.
2. **Orion / aiox-master (opcional, 5min):** aplicar I-13 (passo 1.5 SPEC §11.3: deletar webhook antigo antes do bootstrap), I-16 (adicionar teste 410 em SPEC §12.1), I-17 (formalizar RF-29 worker anexo). Não bloqueia abertura de épicos, vira nota nas stories afetadas.
3. **@pm:** criar 6 épicos:
   - **Épico 0** (Fase 0): Schema + Bootstrap inicial
   - **Épico 1** (Fase 1): Webhook + HMAC + 25 eventos task/comment
   - **Épico 2** (Fase 2): Anexos + checklist + time + views + estrutura
   - **Épico 3** (Fase 3): Reconciliação 15min
   - **Épico 4** (Fase 4): Legacy + doc + issue (JÁ EXECUTADO — pode virar épico fechado registrando o que foi feito)
   - **Épico 5** (Fase 5): Frontend read-only ampliado
4. **@pm:** adicionar no DoD de cada story de Épico 0: "rollback procedure documentado (DROP COLUMN / DROP TABLE específicos)".

**Issues MEDIUM (I-16) viram nota na story de teste/regressão da Fase 4.** **LOW (I-13..I-15, I-17, I-18)** ficam em backlog de polimento por fase.

---

## Anexo — Resumo checklist po-master v2

| # | Categoria | v1 | v2 | Notas v2 |
|---|-----------|----|----|----------|
| 1 | Project Setup & Initialization | PASS | **PASS** | Brownfield, schema parcial confirmado. |
| 2 | Infrastructure & Deployment | CONCERNS | **PASS** | I-4 v1 resolvido (sem trigger sem worker). Cutover §11.3 SPEC OK com nota I-13. |
| 3 | External Dependencies & Integrations | PASS | **PASS** | ClickUp v2 API, Supabase Storage, mesma stack. |
| 4 | UI/UX Considerations | CONCERNS | **PASS + nota** | Drawer 100% read-only sem ambiguidade; I-15 (virtualização) só LOW. |
| 5 | User/Agent Responsibility | PASS | **PASS** | Mariza dogfood, Heitor+Hugo dev, Kaique sponsor. |
| 6 | Feature Sequencing & Dependencies | CONCERNS | **PASS** | I-2/I-4 v1 resolvidos. 6 fases ordenadas, nenhuma dependência circular. |
| 7 | Risk Management (Brownfield) | CONCERNS | **PASS + ressalva** | I-3 (loop) eliminado por escopo. Rollback per story ainda DoD-pendente. |
| 8 | MVP Scope Alignment | PASS+res | **PASS** | Out-of-scope §7 explícito; legacy formalizado. |
| 9 | Documentation & Handoff | PASS | **PASS+** | doc legacy exemplar; runbook ainda [NEW] (bloquear DoD Fase 5). |
| 10 | Post-MVP Considerations | PASS | **PASS** | Reativação Gobbi cenários §7 do legacy doc. |

**Overall readiness: ~90%** (vs 78% v1). Gaps são DoD-discipline (rollback per story, teste legacy 410, runbook por fase), não substância de PRD.

**Go/No-Go: GO sem gates.**

---

*Assinado: Pax (Balancer), AIOX Product Owner — 2026-05-26 (rodada 2 / v2)*
