# PRD — ClickUp → Spalla Mirror 100% (One-Way Passive Mirror)

- **ID:** PRD-CLICKUP-MIRROR-2026-05-26
- **Data:** 2026-05-26
- **Versão:** v2 (revisada após gate PO + clarificação de escopo)
- **Autor:** Orion (aiox-master) por solicitação de Kaique Rodrigues
- **Status:** Draft v2 — pronto para revalidação PO
- **Companion:** `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
- **Legado relacionado:** `docs/legacy/create-milestone-pause.md`
- **Histórico:** v1 (escopo bidirecional) substituído por v2 após decisão de 2026-05-26 — Spalla é **read-only completo**.

---

## 1. Resumo executivo

Tornar o Spalla um **espelho passivo 100% one-way** do ClickUp Case (workspace Allin). Spalla é **somente leitura**: tudo que existe no ClickUp aparece no Spalla automaticamente, mas nenhuma criação ou edição parte do Spalla — operador edita no ClickUp e o reflexo chega em segundos.

Hoje a integração existe mas é parcial: espelha status, prioridade e descrição. Perde **comentário, anexo, assignee, due date, time tracking, checklist, dependência, tag, custom field, view, mudança de list/folder/space, criação/exclusão de task**. Resultado: operador precisa abrir o ClickUp pra qualquer decisão não-status, e o Spalla nunca é fonte confiável de leitura.

A meta é: **tudo que acontece no ClickUp aparece no Spalla em ≤5s** (webhook) **e em ≤15min** (reconciliação se webhook falhar), **eliminando a necessidade de abrir o ClickUp para LER** qualquer informação. Deep-link vira atalho oportunista pra **editar** (`✏️ Editar no ClickUp`), nunca fallback de leitura.

**Bootstrap inicial:** primeira ativação puxa o workspace inteiro do ClickUp Allin (todos os spaces, folders, lists, tasks, comments, attachments, custom fields, views, members, tags) — Spalla começa como espelho completo no dia 1, não "do dia 1 pra frente".

**Push Spalla → ClickUp (criar/editar/comentar) está fora do escopo.** O endpoint legado `create-milestone` (criava MARCO no ClickUp quando call era agendada) é **pausado** e documentado em `docs/legacy/create-milestone-pause.md` — código preservado, reativável por flag de ambiente quando estratégia mudar (cenário "Gobbi opera fora do ClickUp").

## 2. Contexto e estado atual

### 2.1 O que já existe (verificado no código em 2026-05-26)

**Modelo de dados** (`supabase/migrations/20260323100318_clickup_model.sql`):
- `spalla_members` com `clickup_user_id` + `clickup_username`
- `god_spaces.clickup_space_id` (1 space mapeado: Jornada `90114112693`)
- `god_lists.clickup_list_id` (4 listas mapeadas: 3 sprints reais + backlog)
- `god_tasks.operon_id` + `clickup_url` + `clickup_synced_at`

**Tabelas espelho existentes** (`sql/migrations/07-SQL-god-tasks-schema.sql` + complementos):
- `god_task_subtasks` (com status/datas após enhancement `20260323210000`)
- `god_task_checklist`
- `god_task_comments` (`author TEXT, texto TEXT, created_at`)
- `god_task_handoffs`
- `god_task_dependencies`
- `god_task_tags` + `god_task_tag_relations`
- `god_task_field_defs` + `god_task_field_values` (custom fields prontos)
- `god_task_templates`
- `god_task_notifications`

**Endpoints** (`app/backend/14-APP-server.py`):
- `GET /api/clickup/command-center` — pull live sprint+backlog
- `POST /api/clickup/import-all` — import autenticado
- `POST /api/clickup/sync-subtasks` — popula `god_task_subtasks`
- `POST /api/clickup/push/<task_uuid>` — **será descontinuado** (push manual)
- `POST /api/clickup/create-milestone` — **será descontinuado** (vai pra legado)
- `POST /api/clickup/webhook` — recebe webhook (só 3 eventos hoje)
- `POST /api/cron/sync-calendar-to-clickup` — **será descontinuado** (vai pra legado)

### 2.2 O que falta (gap pro espelho 100% read-only)

| # | Gap | Categoria |
|---|---|---|
| 1 | Webhook handler cobre 3 de ~25 eventos | Backend |
| 2 | Endpoint webhook é aberto (sem HMAC) | Segurança |
| 3 | Sem idempotência (mesmo evento processa N vezes em retry) | Backend |
| 4 | Sem auto-registro de webhook via API ClickUp | Operação |
| 5 | Sem bootstrap inicial (puxar tudo de uma vez) | Backend |
| 6 | `god_task_comments` não tem `clickup_comment_id`, `parent_id`, `resolved`, `reactions` | Schema |
| 7 | `god_task_subtasks` não tem `clickup_id` (sync por nome quebra) | Schema |
| 8 | `god_task_checklist` sem `clickup_id` por item | Schema |
| 9 | **Falta** `god_task_assignees` (M:N) — hoje `responsavel TEXT` aceita só 1 | Schema |
| 10 | **Falta** `god_task_attachments` (com download p/ Supabase Storage) | Schema |
| 11 | **Falta** `god_task_time_entries` (time tracking) | Schema |
| 12 | **Falta** `god_task_watchers` | Schema |
| 13 | **Falta** `god_task_activity_log` (raw event audit + dedupe) | Schema |
| 14 | **Falta** `god_clickup_webhooks` (registro + monitor de health) | Schema |
| 15 | **Falta** `god_clickup_sync_state` (last_synced_at por list pro reconciler) | Schema |
| 16 | **Falta** `god_folders` (Space → Folder → List no Spalla igual ClickUp) | Schema |
| 17 | **Falta** `god_views` (espelho das views do ClickUp: lista/board/gantt + filtros) | Schema |
| 18 | Sem campos `due_date`, `start_date`, `time_estimate`, `time_spent`, `archived` em `god_tasks` | Schema |
| 19 | Lists/folders/spaces criados no ClickUp não aparecem no Spalla | Backend |
| 20 | Reconciliação periódica não existe | Backend |
| 21 | Sem render de comentários, anexos, time entries, views no frontend | Frontend |
| 22 | Sem navegação Space → Folder → List no frontend | Frontend |
| 23 | RLS faltando nas tabelas novas | Segurança |

## 3. Objetivos e métricas de sucesso

### 3.1 Objetivos

| Cód | Objetivo |
|---|---|
| **OBJ-1** | Cobertura de eventos: 25/25 eventos de webhook ClickUp processados |
| **OBJ-2** | Latência ClickUp → Spalla ≤5s (p95) via webhook |
| **OBJ-3** | Reconciliação automática ≤15min se webhook falhar |
| **OBJ-4** | Zero ação de **leitura** exige abrir o ClickUp — operador completa fluxo de leitura inteiro no Spalla |
| **OBJ-5** | Auto-registro de webhook na primeira inicialização + monitor de saúde |
| **OBJ-6** | Anexos baixados pro Supabase Storage com URL assinada Spalla (não depende de ClickUp CDN) |
| **OBJ-7** | Spaces/Lists/Folders/Views novos no ClickUp aparecem no Spalla automaticamente |
| **OBJ-8** | Bootstrap inicial completo: workspace Allin sincronizado em ≤2h numa execução |
| **OBJ-9** | Navegação Space → Folder → List no frontend espelha hierarquia do ClickUp |

### 3.2 Métricas (KPIs)

| KPI | Hoje | Meta |
|---|---|---|
| Eventos webhook cobertos | 3 | 25 |
| Latência mediana ClickUp→Spalla | n/a (não medido) | ≤2s |
| Taxa de divergência (eventos perdidos vs reconciliação) | desconhecido | ≤0,5% |
| Tabelas espelho preenchidas | 4/16 | 16/16 |
| Cliques no deep-link/dia | alto (operação) | ≥90% dos cliques são "✏️ Editar" (intencional), <10% são "fui pra ler" |
| MTTR webhook caído | manual | ≤5min via auto-healing |
| Bootstrap inicial: tempo até "Spalla espelho 100%" no dia 1 | n/a | ≤2h pra workspace inteiro |

## 4. Personas e jornadas

### 4.1 Personas

- **Operador (Mariza, Lara)** — abre Spalla 100x/dia, gerencia 92 mentorados. **Dor atual:** "Se o comentário não chega no Spalla, eu nem sei que existiu." **Dor resolvida:** Vê TUDO no Spalla; só abre ClickUp quando quer ESCREVER.
- **Estrategista (Queila)** — comenta dentro do ClickUp porque é onde o time trabalha. **Dor:** Comentário fica preso lá pra quem usa Spalla. **Resolvida:** Espelhado automático.
- **Dev (Heitor, Hugo)** — ClickUp como fonte de sprint. **Dor:** Spalla mostra dados de ontem. **Resolvida:** Webhook + reconciler garantem espelho live.
- **Kaique (head)** — quer Spalla como cockpit único de **leitura**. **Dor resolvida:** Spalla vira janela completa; ClickUp continua ferramenta de escrita do time.

### 4.2 Jornadas-chave

**Cenário 0 — Bootstrap inicial (única vez, dia do deploy):**
1. Admin roda comando `POST /api/clickup/admin/bootstrap-full` autenticado.
2. Backend percorre workspace Allin: spaces → folders → lists → tasks (com paginação) → comments → attachments (download paralelo) → custom_fields → views → members → tags.
3. Popula todas as tabelas `god_*`. Tempo esperado: ≤2h.
4. Ao final, dispara registro automático do webhook (RF-30).
5. Mariza abre o Spalla e vê tudo igualzinho ao ClickUp **desde o primeiro segundo**.

**Cenário 1 — Comentário pinga (operação contínua):**
1. Queila comenta na task `Dossiê Camille v2` no ClickUp.
2. ClickUp dispara webhook `taskCommentPosted`.
3. Backend Spalla valida HMAC, dedupe por `event_id`, insere em `god_task_comments` com `clickup_comment_id`, `author=Queila`, `texto=...`.
4. Frontend Spalla (drawer da task aberto OU lista de notificações) atualiza em ≤5s (long-poll).
5. Mariza **lê** o comentário sem abrir ClickUp. Se quiser responder: clica `✏️ Responder no ClickUp` (deep-link).

**Cenário 2 — Anexo baixa:**
1. Heitor anexa `mockup-v3.png` numa task no ClickUp.
2. Webhook `taskAttachmentPosted` → backend baixa do CDN ClickUp → upload pro Supabase Storage bucket `spalla-clickup-attachments` → grava em `god_task_attachments` com `storage_path`, `mime`, `size`.
3. Frontend mostra thumb + botão download interno. Operador pega o anexo do Spalla mesmo se ClickUp ficar fora do ar.

**Cenário 3 — Estrutura cresce (list/folder/space novos):**
1. Queila cria folder `Mentorados 2026-Q3` no ClickUp.
2. Webhook `folderCreated` → backend insere em `god_folders`.
3. Sidebar do Spalla recarrega árvore Space → Folder → List automático.
4. Mariza vê novo folder sem refresh manual.

**Cenário 4 — Reconciliação salva o dia:**
1. Webhook fica offline por 2h (deploy quebrado, rede degrada).
2. Cron `clickup-reconcile` roda 15min, busca `tasks?date_updated_gt={last_sync_ms}` por list.
3. Reaplica diffs nas tabelas espelho usando o mesmo pipeline do webhook (idempotente).
4. Operador nunca percebe; logs registram backfill.

**Cenário 5 (anti-jornada — explicitamente fora de escopo):**
1. Mariza tenta comentar no drawer do Spalla.
2. Spalla NÃO tem campo de comentário interativo. Mostra apenas um botão `✏️ Comentar no ClickUp` que abre `clickup_url` em nova aba.
3. Mariza comenta no ClickUp.
4. Webhook chega no Spalla (cenário 1) e o comentário dela aparece no drawer dela mesma — **com latência de webhook**, não inline.

## 5. Requisitos funcionais (RF)

### 5.1 Schema — extensões necessárias

| RF-01 | Adicionar em `god_tasks`: `due_date_ts BIGINT`, `start_date_ts BIGINT`, `time_estimate_ms BIGINT`, `time_spent_ms BIGINT`, `archived BOOLEAN`, `clickup_status_id VARCHAR(50)`, `clickup_list_id VARCHAR(50)`, `clickup_parent_id VARCHAR(50)`, `last_event_id VARCHAR(150)`, `webhook_version INT DEFAULT 0` |
| RF-02 | Adicionar em `god_task_subtasks`: `clickup_id VARCHAR(50) UNIQUE`, `clickup_synced_at TIMESTAMPTZ`, `clickup_status TEXT` |
| RF-03 | Adicionar em `god_task_checklist`: `clickup_id VARCHAR(50)`, `clickup_checklist_group_id VARCHAR(50)`, `assignee_id VARCHAR(50)` |
| RF-04 | Adicionar em `god_task_comments`: `clickup_comment_id VARCHAR(50) UNIQUE`, `parent_comment_id VARCHAR(50)`, `resolved BOOLEAN DEFAULT false`, `reactions JSONB`, `assignee TEXT`, `mentions TEXT[]`, `edited_at TIMESTAMPTZ`, `raw JSONB` |
| RF-05 | Adicionar em `god_task_dependencies`: `clickup_dep_id VARCHAR(50)`, `dep_type TEXT CHECK (dep_type IN ('blocking','waiting_on'))` |
| RF-06 | Adicionar em `god_task_tags`: `clickup_tag_name VARCHAR(100)`, `cor VARCHAR(20)` |

### 5.2 Schema — tabelas novas

| RF-10 | Criar `god_folders(id VARCHAR PK, space_id FK, clickup_folder_id UNIQUE, nome, ordem, ativo, timestamps)` |
| RF-11 | Criar `god_task_assignees(task_id UUID FK, member_id VARCHAR(50) FK, role TEXT DEFAULT 'assignee', assigned_at TIMESTAMPTZ, PRIMARY KEY (task_id, member_id, role))` — substitui `responsavel TEXT` (single) |
| RF-12 | Criar `god_task_attachments(id UUID PK, task_id UUID FK, clickup_attachment_id UNIQUE, filename, mime, size_bytes, storage_path, clickup_url, uploaded_by, uploaded_at, download_status, raw JSONB)` |
| RF-13 | Criar `god_task_time_entries(id UUID PK, task_id UUID FK, clickup_entry_id UNIQUE, member_id, start_ms, end_ms, duration_ms, description, billable, raw)` |
| RF-14 | Criar `god_task_activity_log(id BIGSERIAL PK, task_id UUID, clickup_task_id, event_type, event_id VARCHAR UNIQUE, source TEXT, payload JSONB, received_at, processed_at, outcome, error, latency_ms)` |
| RF-15 | Criar `god_clickup_webhooks(id UUID PK, clickup_webhook_id UNIQUE, team_id, endpoint_url, events[], secret_hash, status, last_event_at, last_ping_at, fail_count)` |
| RF-16 | Criar `god_clickup_sync_state(scope TEXT, scope_id VARCHAR, last_synced_at_ms BIGINT, last_run_at, last_error, events_replayed, PRIMARY KEY (scope, scope_id))` |
| RF-17 | Criar `god_views(id VARCHAR PK, clickup_view_id UNIQUE, parent_type TEXT CHECK (parent_type IN ('space','folder','list')), parent_id VARCHAR, nome, tipo TEXT CHECK (tipo IN ('list','board','calendar','gantt','table','timeline','workload','activity','map','chat','doc','embed','form','whiteboard','mind_map')), config JSONB, ordem, ativo, timestamps)` |

### 5.3 Bootstrap inicial (carga única antes do webhook)

| RF-20 | Comando admin autenticado `POST /api/clickup/admin/bootstrap-full?team_id={id}` |
| RF-21 | Sequência ordenada: members → spaces → folders → lists → views → tasks → subtasks → assignees → comments → attachments → checklist → time_entries → dependencies → tags → custom_field_defs → custom_field_values |
| RF-22 | Paginação ClickUp respeitada (`page=0..N` em endpoints de listagem) — não estourar memória; processar em lotes de 100 |
| RF-23 | Anexos: enfileirar download (não baixar inline durante bootstrap pra não travar) — worker pega depois |
| RF-24 | Idempotente: rodar 2 vezes não duplica nada (todos os `INSERT ... ON CONFLICT DO NOTHING` ou `UPSERT` por `clickup_*_id`) |
| RF-25 | Modo `BOOTSTRAP_DRY_RUN=true`: simula sem escrever, retorna contagens previstas |
| RF-26 | Progress reporting: backend grava em `god_clickup_sync_state(scope='global', scope_id='bootstrap')` com `events_replayed` (contagem incremental) e `last_run_at` (heartbeat) |
| RF-27 | Bootstrap respeita rate limit ClickUp (100 req/min/token): token bucket no client compartilhado |
| RF-28 | Ao terminar bootstrap com sucesso, dispara auto-registro do webhook (RF-30) automaticamente |

### 5.4 Webhook — cobertura completa

| RF-30 | Validar header `X-Signature` HMAC SHA-256 contra `CLICKUP_WEBHOOK_SECRET` antes de processar |
| RF-31 | Dedupe por `webhook_id+history_items[].id` (chave em `god_task_activity_log.event_id`) — segundo POST do mesmo evento = no-op |
| RF-32 | Persistir TODO payload em `god_task_activity_log` antes de processar (audit + replay) |
| RF-33 | Cobrir eventos task: `taskCreated`, `taskUpdated`, `taskDeleted`, `taskStatusUpdated`, `taskPriorityUpdated`, `taskMoved`, `taskAssigneeUpdated`, `taskDueDateUpdated`, `taskStartDateUpdated`, `taskTimeEstimateUpdated`, `taskTimeTrackedUpdated`, `taskTagUpdated`, `taskTagRemoved`, `taskCustomFieldUpdated` |
| RF-34 | Cobrir eventos comment: `taskCommentPosted`, `taskCommentUpdated`, `taskCommentDeleted` |
| RF-35 | Cobrir eventos attachment: `taskAttachmentPosted` (com download → Storage) |
| RF-36 | Cobrir eventos checklist: `taskChecklistCreated`, `taskChecklistUpdated`, `taskChecklistDeleted`, `taskChecklistItemCreated`, `taskChecklistItemUpdated`, `taskChecklistItemDeleted` |
| RF-37 | Cobrir eventos estrutura: `listCreated`, `listUpdated`, `listDeleted`, `folderCreated`, `folderUpdated`, `folderDeleted`, `spaceCreated`, `spaceUpdated`, `spaceDeleted` |
| RF-38 | Em `taskCreated` sem `operon_id` correspondente em `god_tasks`: inserir nova row resolvendo `list_id`, `folder_id`, `space_id`, `mentorado_id` |
| RF-39 | Em `taskDeleted`: marcar `god_tasks.archived=true` (não DELETE físico — preservar histórico) |

### 5.5 Auto-registro e operação

| RF-40 | Comando `POST /api/clickup/admin/register-webhook` (auth) chama `POST https://api.clickup.com/api/v2/team/{team_id}/webhook` com endpoint público do Spalla + lista completa de eventos + secret recém-gerado |
| RF-41 | Health-check `GET /api/clickup/admin/webhook-health` mostra status + last_event_at + fail_count + tempo desde último ping |
| RF-42 | Auto-healing: se `fail_count >= 5` ou `last_event_at > 1h`, re-registrar webhook automaticamente |
| RF-43 | Em deploy novo (mudança de URL), comando idempotente atualiza ou cria webhook sem dependência manual |

### 5.6 Reconciliação

| RF-50 | Cron `clickup-reconcile` rodando a cada 15min |
| RF-51 | Pra cada `god_lists.clickup_list_id`: chama `GET /list/{id}/task?date_updated_gt={last_synced_at_ms}&include_closed=true&subtasks=true` |
| RF-52 | Diff por `date_updated`: tasks novas/atualizadas atualizam tabelas espelho usando mesmo pipeline do webhook (idempotente) |
| RF-53 | Atualiza `god_clickup_sync_state` por list com timestamp do `date_updated` máximo retornado |
| RF-54 | Métrica observabilidade: registrar `reconcile_runs`, `events_replayed`, `error_count` em `god_clickup_sync_state.last_error` |
| RF-55 | Reconciler ignora eventos < 24h se webhook está saudável (otimização) — full mode só semanalmente |
| RF-56 | Reconciler é o **único** consumidor de rate limit ClickUp em regime normal (sem webhook) — token bucket compartilhado com bootstrap |

### 5.7 Out-of-scope: criação Spalla → ClickUp

| RF-60 | **Não implementar** push de nenhum tipo (task/comment/attachment/assignee/checklist). Operador edita no ClickUp. |
| RF-61 | Endpoint legado `/api/clickup/create-milestone` retorna `410 Gone` por default com header `X-Spalla-Hint: set LEGACY_CREATE_MILESTONE=true to re-enable. See docs/legacy/create-milestone-pause.md` |
| RF-62 | Cron `/api/cron/sync-calendar-to-clickup` desabilitado por env `CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED=false` (default) — código preservado no repo |
| RF-63 | Endpoint `/api/clickup/push/<task_uuid>` removido do roteador (chamada retorna 404 padrão) — função `_handle_clickup_push` marcada `@deprecated` mas preservada |
| RF-64 | Doc `docs/legacy/create-milestone-pause.md` criada com instruções de reativação para o Gobbi |
| RF-65 | Issue no GitHub do repo upstream `case-company/spalla-dashboard` com label `legacy`, `decision-record`, `wontfix-by-design` rastreando a decisão |

### 5.8 Frontend (read-only)

| RF-70 | Drawer da task em `11-APP-app.js` renderiza: comentários (timeline), anexos (preview/download), assignees (avatares), checklist (visualização, sem toggle), time entries (lista + soma), dependencies (lista com link interno), custom fields (key-value read-only), watchers, tags |
| RF-71 | **Nenhum botão de escrita no drawer** — apenas botões de leitura + `✏️ Editar no ClickUp` (abre `clickup_url`) |
| RF-72 | Sidebar de navegação espelha hierarquia ClickUp: Space → Folder → List → Task (árvore expansível) |
| RF-73 | Página `/views` lista todas as views espelhadas em `god_views`, agrupadas por parent (space/folder/list). Cada view mostra o tipo (list/board/etc) — render exato fica em fase posterior, MVP só lista e link |
| RF-74 | Indicador de sync por task: ícone verde/amarelo/vermelho conforme `clickup_synced_at` recente ou `god_task_activity_log.error` |
| RF-75 | Página `/admin/clickup` mostra: webhook status, last_event_at, fail_count, eventos por hora (gráfico), tabela de eventos com erro pra replay manual, status do bootstrap inicial (RF-26) |
| RF-76 | Live update via long-poll: `GET /api/tasks/{id}/changes?since=...` retorna delta com timeout 25s no servidor |

## 6. Requisitos não-funcionais (RNF)

| RNF-1 | Webhook handler responde 200 em ≤200ms (processamento assíncrono via thread/queue interna) |
| RNF-2 | Reconciler aguenta 5k tasks/list × 50 lists sem timeout |
| RNF-3 | Bootstrap inicial completa workspace Allin em ≤2h (estimativa baseada em rate limit 100 req/min) |
| RNF-4 | Anexos: download síncrono se ≤5MB, async (job) se maior |
| RNF-5 | HMAC SHA-256 obrigatório — sem secret = 401 |
| RNF-6 | Rate limit do ClickUp (100 req/min/token) respeitado em **bootstrap + reconcile** — backoff exponencial + token bucket no client compartilhado |
| RNF-7 | Logs estruturados (JSON) em todos os handlers — `event_id`, `task_id`, `latency_ms`, `outcome` |
| RNF-8 | RLS em todas as novas tabelas — leitura `authenticated`, escrita `service_role` |
| RNF-9 | Migrations idempotentes (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`) |
| RNF-10 | Storage Supabase bucket dedicado pra anexos (`spalla-clickup-attachments`) com signed URL TTL 1h |
| RNF-11 | Latência ponta-a-ponta (operador comenta no ClickUp → vê no Spalla) ≤5s p95, ≤10s p99 |

## 7. Out-of-scope (fase 1)

- **Edição de qualquer tipo pelo Spalla** — comentário, status, prioridade, anexo, checklist, assignee, custom field, tag. Tudo read-only.
- **Push Spalla → ClickUp** — incluindo o legado `create-milestone` (pausado, ver `docs/legacy/`).
- **Render exato das views do ClickUp** — fase 1 só armazena config das views (`god_views.config JSONB`), render fica como "lista de views disponíveis + tipo + link `Abrir no ClickUp`". Render visual de board/gantt/calendar fica pra fase 2.
- **Goals, Docs, Whiteboards, Forms, Chat, Mind Maps** do ClickUp — só Tasks/Lists/Folders/Spaces/Comments/Attachments/Time/Custom Fields/Views básicas.
- **Histórico antes da migration** — bootstrap puxa estado atual; mudanças anteriores ao bootstrap não são reconstruídas.
- **Notificações push** (e-mail, Discord) — fase 1 só guarda dados; alertas vêm depois.

## 8. Riscos e mitigações

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| Rate limit ClickUp estoura no bootstrap | Alta | Médio | Token bucket 90/min + backoff + lote 100 por chamada |
| Bootstrap inicial leva >4h e operação fica em "limbo" | Média | Médio | Modo dry-run primeiro pra estimar; bootstrap em janela de manutenção; progress visível em `/admin/clickup` |
| Migration quebra prod (ALTER em god_tasks com X linhas) | Média | Alto | Migration em janela manutenção + `ADD COLUMN IF NOT EXISTS` + nullables |
| Anexo gigante quebra fila de download | Baixa | Médio | Limit 100MB; async via background worker |
| ClickUp muda API (v2 → v3) | Baixa | Alto | Wrapper único `clickup_client.py` |
| Webhook URL fica fora do ar | Média | Médio | Reconciler 15min vira fallback automático |
| Custom item types (MARCO) não cobertos | Média | Baixo | Tratar como tipo extra de task em `god_tasks.tipo`; bootstrap detecta tipos do workspace e popula |
| Workspace Allin tem >50 lists ativas | Alta | Médio | Paginação + queue durante bootstrap; reconciler paraleliza |
| Custom field DEFINITION (não valor) criado novo passa despercebido | Média | Médio | Webhook `taskCustomFieldUpdated` traz def; bootstrap captura tudo dia 1; reconcile semanal full mode recaptura defs |
| Views com filtros complexos não renderizam fiel | Alta | Baixo | Out-of-scope na v1; só armazenar config + tipo + link "abrir no ClickUp" |
| Operador tenta editar e fica confuso "por que não dá?" | Média | Médio | UX clara: botões de escrita ausentes; tooltip "Spalla é leitura — edite no ClickUp" + ícone `✏️ Editar no ClickUp` proeminente |

## 9. Plano de fases

### Fase 0 — Bootstrap inicial e schema base (3-4 dias)
- Migrations 0.1: extensões em `god_tasks`, `god_task_comments`, `god_task_subtasks`, `god_task_checklist`, `god_task_tags`, `god_task_dependencies` (RF-01..06)
- Migrations 0.2: tabelas novas `god_folders`, `god_task_assignees`, `god_task_attachments`, `god_task_time_entries`, `god_task_activity_log`, `god_clickup_webhooks`, `god_clickup_sync_state`, `god_views` (RF-10..17)
- RLS em todas (RNF-8)
- Backfill: `responsavel TEXT` → `god_task_assignees` (M:N)
- Comando `bootstrap-full` (RF-20..28) com dry-run

### Fase 1 — Webhook expandido + segurança (3-4 dias)
- HMAC validação (RF-30)
- Dedupe + activity log (RF-31..32)
- Handler de eventos task completos (RF-33)
- Handler de comments (RF-34)
- Auto-registro + health (RF-40..43)

### Fase 2 — Anexos + checklist + time + structure + views (3-4 dias)
- Handler `taskAttachmentPosted` + download Storage (RF-35)
- Handler checklist completo (RF-36)
- Handler time tracking
- Handler estrutura (lists/folders/spaces) (RF-37)
- Bootstrap de views + handler básico

### Fase 3 — Reconciliação (1-2 dias)
- Cron + endpoint (RF-50..56)
- Métricas básicas

### Fase 4 — Legacy + documentação (1 dia)
- Mover `_handle_create_clickup_milestone` pra modo legado com env `LEGACY_CREATE_MILESTONE=false` (RF-61)
- Desabilitar cron Calendar→ClickUp por env (RF-62)
- Garantir `docs/legacy/create-milestone-pause.md` (RF-64)
- Abrir issue GitHub `case-company/spalla-dashboard` com label `legacy` (RF-65)
- Remover `_handle_clickup_push` do roteador (RF-63)

### Fase 5 — Frontend read-only ampliado (3-5 dias)
- Drawer expandido com todos os campos espelho (RF-70..71)
- Sidebar Space → Folder → List (RF-72)
- Página `/views` lista views espelhadas (RF-73)
- Live update long-poll (RF-76)
- Indicadores de sync + página `/admin/clickup` (RF-74..75)

**Total estimado: 14-20 dias úteis = 3-4 semanas.**

Comparativo com v1 do PRD (bidirecional): -7 dias úteis pelo corte de push, +3 dias úteis por bootstrap completo + views. Net: **menos trabalho e menos risco**.

## 10. Critérios de aceite

| AC-1 | Comento no ClickUp → vejo no Spalla em ≤5s sem F5 (drawer aberto) ou ≤15s (reload) |
| AC-2 | Anexo no ClickUp → baixa pro Storage Spalla + thumb aparece no drawer |
| AC-3 | Crio task no ClickUp → vejo no Spalla ≤5s na list correta (Space → Folder → List) |
| AC-4 | Mato webhook (URL 404) por 1h → cron 15min reconcilia tudo sem perda |
| AC-5 | Painel `/admin/clickup` mostra last_event_at < 60s em estado saudável |
| AC-6 | Bootstrap inicial completa o workspace Allin (≥X tasks, ≥Y lists, ≥Z folders — números medidos no dry-run) em ≤2h sem erro |
| AC-7 | Custom field DEFINITION criada no ClickUp aparece em `god_task_field_defs` ≤1 reconcile cycle (15min) e seus valores em `god_task_field_values` ≤5s via webhook |
| AC-8 | List/Folder/Space novo no ClickUp aparece no Spalla (sidebar) ≤5s |
| AC-9 | Operador completa fluxo de **leitura** de 1 dia (ler comentários, ver anexos, ver assignees, ver checklist, ver time, ver custom fields) **sem abrir ClickUp** |
| AC-10 | Em load test 1k tasks atualizadas/min via reconcile sustained 5min, **rate de erro 429 do ClickUp = 0** (token bucket + backoff respeitam limite) |
| AC-11 | Página `/views` lista todas as views do workspace Allin com tipo correto (board/list/calendar/gantt/etc) e link "Abrir no ClickUp" funcional |
| AC-12 | Endpoint legado `/api/clickup/create-milestone` com `LEGACY_CREATE_MILESTONE=false` (default) retorna `410 Gone` + hint header |

## 11. Decisões abertas

| ID | Decisão | Recomendação SPEC | Status | Trava qual fase |
|---|---|---|---|---|
| D-1 | Long-poll, SSE ou WebSocket pro live update? | Long-poll (simples) | aberta | Fase 5 |
| D-2 | ~~Push síncrono inline ou queue?~~ | N/A — sem push | **fechada (não há push)** | — |
| D-3 | Anexos: Supabase Storage ou S3 existente? | **Supabase Storage** (RLS nativo, signed URL fácil) | **fechada por Kaique 2026-05-26** | — |
| D-4 | `god_folders` entidade ou prefixo em `god_lists`? | **Entidade `god_folders`** | **fechada por Kaique 2026-05-26** (navegação Space → Folder → List espelha ClickUp) | — |
| D-5 | Reconciler em Vercel cron ou Railway worker? | apscheduler embarcado | aberta | Fase 3 |
| D-6 | Bootstrap inicial bloqueia em janela manutenção ou roda em paralelo com operação? | Janela manutenção | aberta | Fase 0 |

## 12. Stakeholders

- **Sponsor / Product Owner / Tomador de decisão:** Kaique Rodrigues
- **Orquestração:** aiox-master (Orion)
- **Execução de implementação:** `@dev` AIOX autônomo (worktree + PR automation)
- **Validação técnica:** `@qa` AIOX (gates pré-dev + pós-implementação)
- **Modelagem de produto:** `@po`, `@pm`, `@sm` AIOX
- **Operadores do produto final (uso, não implementação):** Mariza, Lara, Queila — usuários do Spalla read-only no dia-a-dia. Citados aqui porque o **valor** do espelho é medido pelo fluxo de leitura deles, não porque participam do dev cycle.
- **Stakeholder legado (futuro):** Gobbi — potencial reativação do push Spalla → ClickUp em cenário "Spalla autônomo" (ver `docs/legacy/create-milestone-pause.md`)

**Nota:** O pipeline de desenvolvimento desta iniciativa é **100% agentes AIOX autônomos**. Não há atribuição de stories a pessoas humanas — `@dev *develop-story` roda autônomo, abre PR, `@qa *review-story` valida, `@devops` cuida de merge/deploy. Kaique decide direção estratégica e aprova marcos.

---

**Próximo passo:** rodar `@po *validate-prd` v2 (esperado: PASS). Se PASS, abrir 5 épicos via `@pm` (Fase 0..5) com rollback procedure no DoD.
