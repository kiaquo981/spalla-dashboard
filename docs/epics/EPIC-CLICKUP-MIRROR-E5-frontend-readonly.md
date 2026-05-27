# Épico E5 — Frontend read-only ampliado

- **ID:** EPIC-CLICKUP-MIRROR-E5-2026-05-26
- **Data:** 2026-05-26
- **Autor:** Bob (Strategist) / aiox-pm
- **Status:** Pronto para `@sm *create-next-story` (após E0+E1+E2+E3 completos)
- **Dependências:** **E0, E1, E2, E3 obrigatórios** (frontend precisa do dado populado + webhook live + reconciler como rede de segurança)
- **Companion docs:**
  - PRD §5.8 (RF-70..76), §10 (AC-1, AC-3, AC-5, AC-8, AC-9, AC-11) — `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
  - SPEC §8 (frontend diffs), §1 (diagrama) — `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
  - Gate PO v2 §findings I-15 — `docs/gates/PO-GATE-CLICKUP-MIRROR-V2-2026-05-26.md`
- **Iniciativa:** ClickUp → Spalla Mirror 100% (One-Way Passive)

---

## 1. Resumo executivo

Tudo que E0..E3 entregam está no banco — mas Mariza não consegue ver. Este épico **expande a UI do Spalla** pra renderizar tudo: comentários no drawer, anexos com thumb, lista de assignees com avatares, checklist com itens marcados, time entries somados, dependencies linkadas, custom fields key-value, watchers, tags coloridas. Tudo **read-only**: nenhum botão de escrita; o único atalho de escrita é `✏️ Editar no ClickUp` que abre o `clickup_url` em nova aba.

Adicionalmente: **sidebar nova** com árvore Space → Folder → List (espelha hierarquia ClickUp), **página `/views`** listando todas as views do workspace Allin (com tipo + link "Abrir no ClickUp"), **página `/admin/clickup`** com health do webhook + bootstrap status + replay de eventos com erro + force-resync, e **live update via long-poll** (servidor timeout 25s) pra Mariza ver mudanças sem F5.

Depois deste épico, **Mariza completa fluxo de leitura de 1 dia sem abrir ClickUp** (AC-9). O ClickUp vira só ferramenta de escrita.

## 2. Escopo

### IN
- **Drawer task expandido (`taskDrawerOpen`)** renderiza tudo via `GET /api/tasks/{id}/full`:
  - Comments timeline (RF-04: clickup_comment_id, author, texto, mentions, edited_at)
  - Attachments (thumb se imagem, download interno via signed URL, link CDN se `too_large`)
  - Assignees (avatares de `god_task_assignees` → `spalla_members`)
  - Checklist (visualização read-only — checked/unchecked, sem toggle)
  - Time entries (lista + soma `duration_ms`)
  - Dependencies (lista linkando pra outras tasks no Spalla via `clickup_dep_id`)
  - Custom fields (key-value via `god_task_field_defs` + `god_task_field_values`)
  - Watchers + tags coloridas
- **Remoção de botões de escrita** no drawer (RF-71): nenhum campo de input para comentário/edição
- **Botão único `✏️ Editar no ClickUp`** (RF-71) que abre `task.clickup_url` em nova aba
- **Sidebar Space → Folder → List** (RF-72) com árvore expansível, contadores por list (tasks abertas / total)
- **Página `/views`** (RF-73) listando `god_views` agrupadas por parent, com tipo (board/calendar/gantt/etc) e link "Abrir no ClickUp"
- **Página `/admin/clickup`** (RF-75) com health webhook + last_event_at + fail_count + eventos/hora (gráfico simples) + tabela de eventos com erro + botões "Replay" e "Force resync"
- **Indicador de sync por task** (RF-74): verde (<60s applied) / amarelo (60s-15min ou no_op) / vermelho (>15min ou error)
- **Live update via long-poll** (RF-76 + D-1 long-poll): `GET /api/tasks/{id}/changes?since=...` com timeout 25s no servidor; cliente reconecta automático
- **Endpoints REST novos** (do SPEC §8.2):
  - `GET /api/tasks/{id}/full`
  - `GET /api/tasks/{id}/changes?since={ts}`
  - `GET /api/structure/tree`
  - `GET /api/views?parent_type={t}&parent_id={id}`
  - `GET /api/attachments/{id}/url` (criado em E2, reusado aqui)
  - `GET /api/admin/clickup/health`
- **Cache-bust** no `10-APP-index.html` (`?v=N` bumpado conforme padrão Spalla)
- **Virtualização opcional** da sidebar se >30 lists (I-15 — lazy expand por folder)

### OUT
- Render visual de board/calendar/gantt das views (out-of-scope v1 — fase 2)
- Comentário interativo no Spalla (anti-jornada do PRD §4.2 cenário 5)
- Edição inline de qualquer campo
- Notificações push (E-mail, Discord) — fora v1
- Renderização de Goals, Docs, Whiteboards, Forms, Chat, Mind Maps do ClickUp (out-of-scope §7 PRD)

## 3. Pré-requisitos

- **E0..E3 completos** — schema, webhook, anexos+estrutura, reconciler
- Dogfood do banco populado (E0+E1 mínimo) pra ter dado realista pra renderizar
- Decisão D-1 (long-poll vs SSE) formalizada (recomendação aceita: long-poll)
- Acesso de Mariza pra dogfood semanal
- Cache-bust strategy do `10-APP-index.html` documentado (padrão Spalla: bump `?v=N` ao mudar JS)

## 4. Requisitos funcionais cobertos

**Do PRD v2:**
- RF-70 (drawer renderiza tudo)
- RF-71 (nenhum botão de escrita + `✏️ Editar no ClickUp`)
- RF-72 (sidebar Space → Folder → List)
- RF-73 (página /views)
- RF-74 (indicador sync por task)
- RF-75 (página /admin/clickup)
- RF-76 (long-poll)
- RNF-11 (latência ponta-a-ponta ≤5s p95 — visível agora porque tem frontend)

## 5. Critérios de aceite

### Do PRD §10 cobertos
- **AC-1** (completa) — Comento no ClickUp → vejo no Spalla em ≤5s sem F5 (drawer aberto via long-poll) ou ≤15s (reload).
- **AC-3** (completa) — Crio task no ClickUp → vejo no Spalla ≤5s na list correta no sidebar.
- **AC-5** (completa) — Painel `/admin/clickup` mostra last_event_at <60s em estado saudável (renderiza dado de E1).
- **AC-8** (completa) — List/Folder/Space novo no ClickUp aparece no Spalla (sidebar) ≤5s.
- **AC-9** — **CRITÉRIO MASTER:** Mariza completa fluxo de leitura de 1 dia (ler comentários, ver anexos, ver assignees, ver checklist, ver time, ver custom fields) **sem abrir ClickUp em nenhum momento**. Audit por Mariza durante 7 dias de dogfood.
- **AC-11** — Página `/views` lista todas as views do workspace Allin com tipo correto (board/list/calendar/gantt/etc) e link "Abrir no ClickUp" funcional.

### Específicos do épico
- **AC-E5.1** — Drawer renderiza 9 seções (comments / attachments / assignees / checklist / time / deps / custom fields / watchers / tags) lendo de `GET /api/tasks/{id}/full`.
- **AC-E5.2** — Nenhum elemento de UI (input, button, textarea) permite edição/criação no drawer. Único botão de mutação visível: `✏️ Editar no ClickUp`.
- **AC-E5.3** — Sidebar carrega árvore via `GET /api/structure/tree` em ≤500ms p95. Se workspace tem >30 lists totais, lazy-expand por folder ativado (I-15).
- **AC-E5.4** — Long-poll: cliente conecta, servidor responde em ≤25s (timeout) ou quando há mudança; cliente reconecta automático sem dropped events.
- **AC-E5.5** — Indicador de sync: 3 cores corretas conforme `clickup_synced_at` + `god_task_activity_log.outcome` (verificado em sample de 10 tasks com timestamps mistos).
- **AC-E5.6** — Cache-bust: bump de `?v=N` no `10-APP-index.html` invalida JS antigo no navegador (testado com hard refresh vs soft refresh).
- **AC-E5.7** — `/admin/clickup` mostra: health (verde/amarelo/vermelho), last_event_at, fail_count, eventos/hora (últimas 24h), tabela de erros com botão "Replay", botão "Force resync" por list.
- **AC-E5.8** — Acessibilidade básica: sidebar navegável por teclado (TAB), drawer fechável por ESC, contraste adequado em modo claro/escuro do Spalla.

## 6. Stories sugeridas (8 stories)

| # | Título | Objetivo de 1 linha |
|---|--------|----------------------|
| E5.S1 | Endpoint backend `GET /api/tasks/{id}/full` | Compõe task + comments + attachments + assignees + checklist + time + deps + custom fields num único JSON |
| E5.S2 | Drawer expandido com 9 seções read-only | Refator `taskDrawerOpen` em `11-APP-app.js` pra renderizar tudo via dados do S1 |
| E5.S3 | Botão `✏️ Editar no ClickUp` + remoção de botões de escrita | Garante RF-71: drawer 100% leitura |
| E5.S4 | Endpoint `GET /api/structure/tree` + sidebar Space→Folder→List | Backend e frontend da árvore com contadores + lazy-expand se >30 lists (I-15) |
| E5.S5 | Página `/views` + endpoint `GET /api/views` | Lista views agrupadas por parent + tipo + link "Abrir no ClickUp" |
| E5.S6 | Long-poll: endpoint `GET /api/tasks/{id}/changes` + cliente reconectante | Servidor timeout 25s; cliente reconecta sem perder eventos |
| E5.S7 | Página `/admin/clickup` + endpoint `GET /api/admin/clickup/health` | Dashboard com health + replay + force-resync; vincula endpoints E1+E3 |
| E5.S8 | Indicador de sync por task + cache-bust + dogfood Mariza 7 dias | Indicador colorido + bump `?v=N` + audit AC-9 (sem abrir ClickUp por 7 dias) |

## 7. Definition of Done do épico

- [ ] Drawer renderiza 9 seções (sample test em 10 tasks de mentorados ativos)
- [ ] Nenhum input/textarea de escrita no drawer (audit visual + grep no JS)
- [ ] Sidebar Space → Folder → List funciona, carrega ≤500ms p95
- [ ] Página `/views` lista 100% das views espelhadas (cross-check com ClickUp manual)
- [ ] Long-poll funcional: Mariza vê comment aparecer ≤5s sem F5 em sample 3 calls
- [ ] `/admin/clickup` mostra health verde quando webhook saudável; vermelho quando broken (chaos test E3)
- [ ] Indicador de sync correto em 10 tasks com timestamps mistos
- [ ] Cache-bust funcionou: dev confirma que sem bump usuário viu JS antigo; com bump vê novo
- [ ] **AC-9 audit:** Mariza usa Spalla por 7 dias e relata se precisou abrir ClickUp pra LER algo. Esperado: 0 vezes.
- [ ] Rollback procedure documentado (§9)
- [ ] Decisão D-1 formalizada (long-poll aceito ou trocado pra SSE se p95 latência apertou)

## 8. Riscos específicos

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| `GET /api/tasks/{id}/full` lento (joins de 9 tabelas) | Alta | Médio | Query única com CTEs ou múltiplas queries paralelas; cache 5s no backend; índices em FKs já em E0 |
| Drawer Alpine.js pesa com muitos comments/anexos (>50 cada) | Média | Médio | Paginação client-side: mostra 20 mais recentes + "Ver mais"; lazy load thumbs |
| Sidebar 50+ lists trava DOM (I-15) | Média | Médio | Lazy-expand por folder ativado se workspace >30 lists; alternativa virtualização (mais trabalho) |
| Long-poll deixa conexões abertas demais (timeout 25s × N tabs) | Média | Médio | Limite max 3 conexões simultâneas por sessão; dropdown reconecta após fechar/abrir tab |
| Operador clica "editar" e fica perdido em qual aba foi pro ClickUp | Baixa | Baixo | Botão abre em nova aba (`target="_blank"`), com hint "abre o ClickUp" no tooltip |
| Cache-bust não funciona (CDN cacheia HTML) | Média | Médio | Header `Cache-Control: no-cache` no HTML; bump `?v=N` apenas no `<script src>` é insuficiente sozinho |
| Mariza acha algum campo faltando ("e os subtasks?") | Alta | Baixo | Subtasks já em `god_task_subtasks` (E0 estendeu); incluir no drawer S2. Dogfood revela outras lacunas |
| `/admin/clickup` exposto sem auth | Baixa | Alto | `check_auth_any() + role admin` em todos os endpoints `/api/admin/*` |
| Indicador de sync mostra vermelho falso (timestamps em fuso errado) | Média | Baixo | Backend retorna timestamps UTC; frontend faz diff em milissegundos sem fuso |
| Long-poll reconecta em loop (servidor sempre retorna vazio) | Baixa | Médio | Servidor inclui `next_check_at` no response; cliente aguarda intervalo mínimo entre reconexões |

## 9. Rollback procedure

**Se drawer novo quebra UX:**
1. Feature flag `?clickup_mirror=v2` no `loadCommandCenterData()`: padrão é v1 (drawer antigo), Mariza opta in via query param. SPEC §11.3 etapa 6 já prevê.
2. Após dogfood validado, remover flag e v2 vira default.

**Se long-poll causa problema (CPU alta no backend, conexões empilham):**
1. Feature flag `CLICKUP_LONGPOLL_ENABLED=false` → cliente cai pra `setInterval` 10s (polling tradicional).
2. Latência sobe pra ≤10s mas sistema funciona.
3. Investigar; ajustar timeout/conexões; re-habilitar.

**Se sidebar trava com workspace grande:**
1. Lazy-expand sempre ativo (não condicional por tamanho).
2. Worst case: feature flag `SIDEBAR_TREE_ENABLED=false` → sidebar volta pra lista plana de lists do v1.

**Se `/admin/clickup` expõe dado sensível:**
1. Imediato: rota retorna 401 hardcoded até auth checar.
2. Investigar role check; corrigir; testar.

**Se cache-bust quebra deploy (usuários veem JS antigo + endpoints novos):**
1. Forçar logout + bump versão major em `?v=N`.
2. Mensagem em banner "Spalla atualizado — recarregue a página".

**Sinal de "rollback necessário":**
- Mariza relata >5 erros JS no console em 1 hora
- Backend CPU >80% sustentado por long-poll
- AC-9 audit falha: Mariza abre ClickUp pra ler algo (frontend incompleto)

## 10. Issues do gate PO v2 endereçados

- **I-15** (LOW) — Sidebar sem virtualização: AC-E5.3 + Story E5.S4 incluem **lazy-expand por folder** quando workspace tem >30 lists. Virtualização real (>100 lists) fica como issue futura se necessário.
- Indiretamente endereça **D-1** (recomendação SPEC §14: long-poll) — formalizada na story E5.S6.

## 11. Estimativa

| Cenário | Dias úteis |
|---------|------------|
| Low (drawer simples, long-poll básico funciona de primeira, Mariza não pede ajustes) | **3** |
| Likely (1-2 rounds de UX com Mariza, lazy-expand precisa ajuste, query `full` precisa otimização) | **4-5** |
| High (long-poll quebra em prod, cache-bust complexo, virtualização sidebar precisa lib nova) | **6** |

Risk-adjusted Pax: 4-6d ⚠.

## 12. Sequenciamento

```
E5.S1 (endpoint /full backend) ──> E5.S2 (drawer 9 seções) ──> E5.S3 (botão editar + remoção write)
                                                                       │
E5.S4 (sidebar tree) ─────────────────────────────────────────────────┤
E5.S5 (página /views) ────────────────────────────────────────────────┤
E5.S6 (long-poll) ────────────────────────────────────────────────────┤
E5.S7 (página /admin/clickup) ────────────────────────────────────────┤
                                                                       │
                                                                       └──> E5.S8 (indicador sync + cache-bust + dogfood)
```

**Paralelizável:** S4, S5, S6, S7 podem rodar em paralelo (4 telas/features independentes) após S1 estar pronto. S2 e S3 são sequenciais dentro do drawer. S8 é último (depende de tudo pra dogfood).

**Janela de dogfood:** S8 é semana inteira de uso real da Mariza — não é "1 dia de trabalho dev" mas calendário. Calibrar expectativa: épico finaliza após Mariza assinar AC-9.

---

**Próximo passo após E0+E1+E2+E3 completos:** `@sm *create-next-story` no E5.S1.
