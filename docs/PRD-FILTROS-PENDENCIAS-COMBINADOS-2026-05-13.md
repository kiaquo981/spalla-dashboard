---
title: "PRD — Filtros de Mentorado + Identificação de Pendências + Combinados→ClickUp"
created: 2026-05-13
source: "Briefing Kaique 13/05 + comentário Hugo (filtro pendências ativas)"
participantes: Kaique Rodrigues, Hugo, Felipe Gobbi, Heitor Sarmenghi, Lara Santos, Mariza Ribeiro
status: draft
epic_ref: EPIC 2 (Tarefas/Follow-up) + EPIC 3 (WhatsApp/Inteligência) + EPIC 8 (Cockpit) do PRD-SPALLA-V2-ONBOARDING-CALL-27-03
---

# PRD — Filtros de Mentorado + Identificação de Pendências + Combinados→ClickUp

> "O filtro do dashboard Operon não está aparecendo, não está funcionando. Não está legal. A gente precisa garantir que aquilo ali está funcionando. Corrigir os filtros de mentorados sem mensagens e corrigir o padrão de identificação de pendências dos mentorados."
> — Kaique, 13/05

> "Não tem como a gente fazer um filtro melhor de pendências que estão ativas com os mentorados? Acho que seria interessante pra caramba pra gente garantir isso."
> — Hugo

> "A ideia é que os combinados se tornem tarefas no ClickUp pro consultor que está responsável por aquele mentorado. Se no grupo tem alguma pendência, alguma coisa que tem que ser feita follow-up, a gente tem processo pra garantir que isso está sendo parciado."
> — Kaique, 13/05

---

## PRINCÍPIO CENTRAL

**Pendência não pode depender da memória da equipe.** Tudo que é prometido, combinado ou solicitado no grupo do mentorado vira artefato rastreável: filtro do dashboard, badge no card, tarefa no ClickUp do consultor responsável. Se Lara prometeu mandar dossiê na sexta, isso é uma tarefa — não um post-it mental.

---

## CONTEXTO — O QUE EXISTE HOJE

### Filtros do dashboard Operon (`#status-filter`)

Implementação atual em `11-APP-app.js:841-853` + `10-APP-index.html:1837`:

| Opção | Lógica | Campo fonte |
|---|---|---|
| Em Dia | `tarefas_atrasadas=0 AND risco∈{baixo,medio}` | `vw_god_overview` |
| Pendência | `tarefas_atrasadas>0 OR msgs_pendentes_resposta>0` | derivado |
| Sem Call 21d+ | `dias_desde_call>21` | `vw_god_overview` |
| Aguardando Resposta | `msgs_aguardando_resposta>0` | derivado de `vw_god_pendencias` |
| Reforço Pendente | `msgs_para_reforcar>0` | derivado de `vw_god_pendencias` |
| Risco Crítico | `risco_churn∈{critico,alto}` | `vw_god_overview` |

**Não existe filtro "Sem Mensagens"** — apesar de `interacoes_semana`, `whatsapp_7d`, `whatsapp_30d` já existirem em `vw_god_overview` e `vw_wa_mentee_weekly_stats`. KPI agregado `mentoradosInativos` é calculado (`11-APP-app.js:4750`) mas não vira filtro de lista.

### Identificação de pendências (trilha de bugs já corrigidos)

| Migration | Data | O que mudou |
|---|---|---|
| `20260409050000_fix_pendencias_excluir_equipe.sql` | 09/04 | Excluiu `eh_equipe=true` da `vw_god_pendencias` |
| `20260409060000_pendencias_consultor_grupo.sql` | 09/04 | Adicionou `consultor_responsavel` + `grupo_whatsapp_id` |
| `20260424000000_pendencias_include_team_outbound.sql` | 24/04 | **Reverteu** o exclude — sumiam 45 pendências reais (equipe→mentee). Adicionou campo `direcao` |
| `20260507120000_fix_orphan_pendencias.sql` | 07/05 | Normalizou 7 órfãs `status=atendida ∧ respondido=false` + trigger preventivo |

Estado atual: view mostra TUDO que requer resposta, distinguindo via `direcao` (`mentee_to_team` vs `team_to_mentee`). Frontend separa em 2 listas (`pendencias` = team_to_mentee, `aguardandoResposta` = mentee_to_team) e expõe contadores `msgs_para_reforcar` + `msgs_aguardando_resposta`.

**O que ainda quebra:**
1. Detecção depende 100% das flags `requer_resposta`/`respondido` que vêm da classificação IA do n8n Scraper v34. Sem garantia de captura — não tem fallback heurístico (regex em "te mando", "vou enviar", "fica de", "combinado").
2. "Resolução" de pendência depende de `respondido_em` ou `status_pendencia='atendida'`. Se a resposta vier num formato que a IA não capta (áudio sem transcrição, sticker, "ok 👍"), pendência fica órfã.
3. Pendência detectada **não vira tarefa rastreável** — fica só como item visual no painel WA Pendências. Se Heitor não abrir o painel naquele dia, perde.

### Padrão de criação de tarefa

3 caminhos existentes:

1. **Manual via UI** — botão "Nova tarefa" no card do mentorado. Grava em `god_tasks` (PR #320).
2. **`_createFollowupTask`** (`11-APP-app.js:3723`) — quando equipe envia msg via Spalla, se toggle `waFollowupEnabled` está ligado, cria task `tipo=follow_up` em `god_tasks` com `follow_up_group_jid`, prazo +2d, vinculado ao grupo. Resolve automaticamente quando mentee responde (TASK-05, `11-APP-app.js:4450-4476`). **Opt-in manual.**
3. **Maestro privado** (backend `14-APP-server.py:7115+`) — equipe descarrega áudio, Whisper transcreve, Gemini Flash extrai N tarefas com `tipo/responsavel/mentorado/prazo_dias/subtasks`. Roda só pra áudio enviado pra um número específico ("Maestro").

ClickUp hoje só recebe **milestone de call** (whitelist onboarding/estrategia/apresentacao/oferta) via `create_clickup_milestone()` em `14-APP-server.py:540`. Task comum (não-milestone) na list do mentorado **não tem caminho automático** — equipe cria manualmente no ClickUp ou no Spalla, dois sistemas, sem sync.

---

## ESCOPO

Três frentes complementares, em ordem de dependência:

```
F1 (filtros UI)        ← fix curto, desbloqueia diagnóstico operacional
   ↓
F2 (taxonomia pend.)   ← define o que conta como pendência
   ↓
F3 (combinado→task)    ← cria artefato persistente da pendência
```

---

## FRENTE 1 — FILTROS DE MENTORADOS

### Story F1.1 — Filtro "Sem Mensagens N dias"

**Como** consultor (Heitor, Lara)
**Quero** filtrar mentorados que não interagem há X dias
**Pra** identificar quem está silencioso antes de virar churn

**Acceptance:**
- Novo item no `<select x-model="ui.filters.status">`: `"Sem Mensagens 7d+"` e `"Sem Mensagens 14d+"`
- Lógica: `m.whatsapp_7d === 0` (campo já existe em `vw_god_overview`)
- Card no Operon Cockpit (linhas 1735-1777 HTML) com count agregado, clicável pra aplicar filtro — mesmo padrão de `sem_call`/`risco_critico`
- Badge contextual no card do mentorado (mc-card): "Silencioso 12d" em vermelho quando `whatsapp_30d=0 AND whatsapp_7d=0`

**Não-objetivo:** detectar inatividade por mensagens só da equipe (sem reciprocidade do mentee) — fica pra F2.

### Story F1.2 — Auditar filtros existentes

**Como** Felipe (operacional)
**Quero** confiar que cada filtro do dropdown retorna o que diz retornar
**Pra** parar de "tem filtro que não aparece"

**Acceptance:**
- Test e2e (`tests/e2e/spalla-smoke.spec.js`) por filtro: aplica → conta resultado → confere contra query SQL bruta
- Documentação inline em `11-APP-app.js:828-877` com referência ao campo fonte de cada filtro (já fiz isso parcialmente em outros PRs — replicar padrão)
- Toast quando filtro retorna 0 + sugestão "nenhum mentorado em [filtro]. [Limpar]" (UX: hoje o usuário acha que quebrou)

### Story F1.3 — Filtros combinados persistem

**Como** Heitor
**Quero** que ao trocar de aba e voltar, meus filtros não resetem
**Pra** manter foco operacional

**Acceptance:**
- `ui.filters.*` persistido em `localStorage` por usuário
- Botão "Limpar" continua zerando tudo
- Link compartilhável (deep link) com filtros no querystring (`?status=sem_mensagens_7d&carteira=Lara`)

---

## FRENTE 2 — IDENTIFICAÇÃO DE PENDÊNCIAS

### Story F2.1 — Taxonomia explícita de pendência

**Como** Hugo (consultor)
**Quero** filtro melhor de pendências ATIVAS
**Pra** garantir que nada cai pelo crack

Decisão técnica: hoje "pendência" = `requer_resposta=true AND respondido=false`. Isso confunde 3 coisas:
- **Dúvida sem resposta** (mentee perguntou, equipe não respondeu)
- **Compromisso pendente** (equipe prometeu, ainda não entregou)
- **Cobrança em aberto** (equipe pediu, mentee ainda não enviou)

**Acceptance:**
- Adicionar coluna `pendencia_tipo` em `interacoes_mentoria` (enum: `duvida` | `compromisso_equipe` | `cobranca_mentee` | `outro`)
- Atualizar prompt do classifier n8n Scraper v34 pra preencher esse campo (já preenche `tipo_interacao` — derivar mecanicamente em SQL como fallback)
- Atualizar `vw_god_pendencias` expondo `pendencia_tipo`
- Frontend ganha 3 sub-filtros (pode ser tabs dentro do painel WA Pendências): "Dúvidas", "Compromissos da equipe", "Cobranças do mentee"
- KPI agregado por tipo no Cockpit

### Story F2.2 — Heurística de combinado (fallback sem IA)

**Como** consultor
**Quero** que mesmo quando a IA falhe em classificar, "vou te mandar amanhã" vire pendência
**Pra** não depender 100% de uma cadeia que já errou antes

**Acceptance:**
- Função SQL `detect_compromisso_heuristic(text, sender_is_team)` retorna boolean
- Padrões: `(te|vou|posso)\s+(mando|envio|passo|trago|preparo|faço)`, `fica de`, `combinad[oa]`, `até\s+(amanhã|sexta|segunda|...)`, `daqui\s+\d+\s+(dia|hora|semana)`
- Trigger `AFTER INSERT ON interacoes_mentoria` aplica a heurística e seta `requer_resposta=true` se a IA não setou e a heurística achou
- Campo novo `pendencia_origem` (`ia` | `heuristica` | `manual`) pra auditoria
- Backfill 1x nas msgs dos últimos 30d pra popular base inicial

**Risco:** falsos positivos. Mitigação: dashboard `/admin/pendencias-heuristica` mostra última semana de detecções heurística com botão "validar/descartar"; descartes alimentam blocklist.

### Story F2.3 — Resolução robusta de pendência

**Como** equipe
**Quero** que pendência seja resolvida mesmo quando a resposta vier em formato que a IA não capta
**Pra** parar de marcar manualmente

**Acceptance:**
- Quando msg nova chega no grupo e há pendência aberta com `direcao` oposta + `created_at < new_msg.timestamp`, marcar `respondido=true` automaticamente se:
  - sender_role bate (compromisso_equipe ⇒ resposta do mentee resolve)
  - OR: gap > 24h e sender é mentee (silêncio quebrado conta)
- Trigger no Postgres `BEFORE INSERT ON interacoes_mentoria` chama função `resolve_pending_compromissos(mentorado_id, sender_is_team, timestamp)`
- Telemetria: contador `pendencias_auto_resolvidas_24h` pra acompanhar precisão
- Bypass manual: equipe pode reverter via botão "reabrir pendência" no painel (3-click max)

---

## FRENTE 3 — COMBINADOS → TAREFAS NO CLICKUP

### Story F3.1 — Sync automático pendência → tarefa ClickUp

**Como** Lara (consultora)
**Quero** que quando eu prometo algo no grupo, vire task automática no meu ClickUp
**Pra** não esquecer e não precisar duplicar registro

**Acceptance:**
- Quando trigger F2.2 detecta `pendencia_tipo='compromisso_equipe'` E `direcao='team_to_mentee'`:
  1. Identifica `consultor_responsavel` em `mentorados`
  2. Busca list ClickUp do mentorado (já tem `find_clickup_list_for_mentee()` em `14-APP-server.py:495`)
  3. Cria task ClickUp (não milestone — task normal): título extraído da msg, descrição com quote + link pro WhatsApp grupo, assignee = consultor (via `spalla_members.clickup_user_id`), prazo extraído da heurística ("amanhã"=+1d, "sexta"=próxima sexta, etc.) ou +3d default
  4. Linka via campo custom `interacao_id` na task ClickUp pra dedup
  5. Grava em `pendencia_clickup_sync` (nova tabela) — status `synced` | `skipped_no_list` | `error`
- Endpoint backend novo: `POST /api/clickup/create-task-from-pendencia` (mesma estrutura do `create-milestone` mas usa `custom_item_id=null` pra task normal)
- Dispara via webhook do Supabase quando trigger F2.2 marca pendência nova OU via cron 5min (fallback)
- Whitelist por tipo de mentorado: começa só pra cohort `N2`, expande gradual

### Story F3.2 — Resolução bidirecional

**Como** consultor
**Quero** que ao fechar a task no ClickUp, a pendência no Spalla também feche
**E vice-versa** — ao mentee responder no WhatsApp resolvendo, a task ClickUp também fecha

**Acceptance:**
- **ClickUp → Spalla:** webhook ClickUp `taskStatusUpdated` configurado pro folder Mentorados → handler `_handle_clickup_webhook_status` busca `interacao_id` no custom field, marca `respondido=true` + `respondido_em=now` + `respondido_por=clickup_sync`
- **Spalla → ClickUp:** trigger F2.3 (auto-resolve) chama `PATCH /api/v2/task/{id}` setando status=closed quando pendência fecha
- Loop infinito evitado: sync grava `pendencia_clickup_sync.last_synced_status` e só propaga em mudança real
- Auditoria: `cron_calendar_sync_log` ganha irmã `pendencia_clickup_sync_log`

### Story F3.3 — Equipe pode promover pendência manualmente

**Como** Heitor
**Quero** ver um item no painel "WA Pendências" e clicar "criar task ClickUp" sem esperar a IA
**Pra** garantir cobertura quando heurística falhar

**Acceptance:**
- Botão "→ ClickUp" em cada card do painel `wa-pendencias` (`10-APP-index.html:1854+`)
- Click chama `/api/clickup/create-task-from-pendencia` com payload manual
- Sucesso: badge "✓ #task_id ClickUp" no card + toast
- Erro `no_list_for_mentee`: toast com link "Criar list no folder Mentorados" (mesmo padrão do schedule call hoje)

---

## DEPENDÊNCIAS & DECISÕES EM ABERTO

### Confirmar antes de implementar

1. **Quem é "consultor responsável" canônico?** Hoje o campo `mentorados.consultor_responsavel` é texto livre (`'Lara'`, `'Heitor'`). Pra atribuir task ClickUp, precisa de FK em `spalla_members.clickup_user_id`. Story: backfill + constraint.
2. **Cohort de rollout** — F3.1 começa só com N2 ou tudo de uma vez? Sugestão: N2 (~15 mentorados) por 1 semana pra calibrar precisão da heurística antes de N1 (~80).
3. **Whitelist de palavras-gatilho** — Hugo/Lara revisam a lista de regex de F2.2 antes do deploy? Recomendo SIM, 30min de session.
4. **Resolução de task ClickUp criada por engano** — botão "isto não era pendência" descarta E manda feedback pra blocklist da heurística? Default proposto: SIM, fecha task + adiciona padrão regex à blocklist por 30d.

### Não-objetivos (out of scope)

- Reescrever o classifier n8n Scraper v34 (continua sendo a fonte primária; heurística é fallback)
- Migração das pendências históricas (>30d) — backfill só dos últimos 30d
- UI mobile-first do painel WA Pendências (separar PR)
- Notificação WhatsApp do consultor quando task é criada (separar PR, depende de F3.1 estar estável)

---

## ROADMAP SUGERIDO

### Sprint 1 (semana de 19/05) — Fundação

- F1.1 (Filtro "Sem Mensagens") — 1 PR frontend, ~3h
- F1.2 (Audit + testes) — 1 PR + e2e, ~6h
- F2.1 (Taxonomia `pendencia_tipo`) — migration + classifier prompt update + view, ~8h

**DoD:** Hugo abre o dashboard segunda 19/05 e consegue filtrar "sem mensagens 7d+" + ver "compromissos da equipe" separado de "dúvidas".

### Sprint 2 (semana de 26/05) — Heurística

- F2.2 (Heurística de combinado + trigger) — 1 PR DB + função SQL, ~10h
- F2.3 (Resolução robusta) — 1 PR, ~6h
- Calibragem com Hugo/Lara — 30min review da regex list

**DoD:** Trigger roda em prod, dashboard `/admin/pendencias-heuristica` mostra detecções da semana, precisão >80% via amostragem manual de 50 itens.

### Sprint 3 (semana de 02/06) — ClickUp Bridge

- F3.1 (Sync pendência→task) — 1 PR backend + webhook + tabela log, ~12h
- F3.3 (Promoção manual) — 1 PR frontend, ~4h
- Rollout N2 only

**DoD:** Pendência detectada em mentorado N2 cria task ClickUp na list correta com assignee certo dentro de 5min. Lara confirma 5 tasks reais criadas na semana.

### Sprint 4 (semana de 09/06) — Bidirecional + Rollout

- F3.2 (Resolução bidirecional via webhook ClickUp) — 1 PR, ~8h
- Expansão N1
- Métricas: dashboard `vw_god_pendencias_health` (qtd_pendencias_abertas, idade_média, taxa_resolução_24h, taxa_falso_positivo)

**DoD:** Loop fechado: Lara fecha task no ClickUp → pendência some do Spalla em <60s. Métricas baseline definidas pra próxima retro.

---

## RISCOS

| Risco | Mitigação |
|---|---|
| Heurística F2.2 cria barulho (falso positivo >20%) | Blocklist + dashboard de validação + canary cohort N2 |
| Sync ClickUp dobra carga manual (consultor fecha em 2 lugares) | F3.2 bidirecional é parte do escopo, não fica pra depois |
| `consultor_responsavel` campo texto livre quebra assignment | Story de backfill + FK como pré-requisito de F3.1 |
| Migração `interacoes_mentoria` em prod (tabela grande, 50k+ rows) | Migration com `ADD COLUMN ... DEFAULT NULL` (não-bloqueante); backfill em batch async |
| Webhook ClickUp tem rate limit e pode falhar silencioso | Cron 5min como fallback de reconciliação + tabela log com retry queue |

---

## REFERÊNCIAS

- Spec original: `docs/PRD-SPALLA-V2-ONBOARDING-CALL-27-03.md` (EPIC 2, 3, 8)
- Migrations atuais: `supabase/migrations/2026040{8,9}_*`, `20260424_*`, `20260507120000_*`
- Implementação atual de filtros: `app/frontend/11-APP-app.js:828-877`, `app/frontend/10-APP-index.html:1735-1841`
- Follow-up task atual: `app/frontend/11-APP-app.js:3723-3752`
- Maestro privado (áudio→tarefa): `app/backend/14-APP-server.py:7115+`
- ClickUp milestone (referência pra F3.1): `app/backend/14-APP-server.py:540-626`

---

# REVISÃO 2026-05-13 (pós-leitura do n8n Scraper v34)

> Esta seção sobrescreve as Frentes 2.1 e 2.2 acima. F1, F2.3 e F3 permanecem válidas como descritas.

## Por que reescrever

Quando rascunhei F2.1/F2.2, parti da hipótese de que a classificação no banco era responsável por preencher pendência — e que o trigger Postgres com regex faria sentido como fallback. **Hipótese errada.** A leitura do workflow `Sistema de Gestão de Whatsapp - Scraper v34` mostrou que:

1. **A classificação é 100% feita NO n8n**, no node `Classificar e Enriquecer Completo`, com regex JavaScript. O banco é só destinatário (`Salvar Interação` → INSERT em `interacoes_mentoria`).
2. **A LLM (OpenRouter, GPT-4o-mini) é usada em outros 4 nodes** (Extrair Tarefa, Extrair Nota, Extrair Lembrete, Agente Consulta), todos disparados por comando explícito da equipe pro Maestro privado. Mensagem comum de grupo nunca passa por LLM.
3. **A regex existente já cobre boa parte do que F2.2 propunha:** `planejou_acao`, `pediu_material`, `pediu_call`, `mencionou_dificuldade`, `demonstrou_travamento`, `executou_acao`, `reportou_venda`, `frustrado`, `sinalizou_desistencia` etc.

Conclusão: F2.2 como originalmente descrita (trigger Postgres com regex paralela) é **redundante e cria 2 fontes de verdade**. Solução real: estender o classifier v34 com 2 derivações pequenas.

## Novo desenho de F2.1 — taxonomia no v34, não em SQL puro

O classifier do v34 já produz `eh_equipe`, `indicadores.planejou_acao`, `eh_pergunta_real`, etc. Falta uma derivação de 10 linhas que cruza esses indicadores num campo único `pendencia_tipo`. Patch completo em `docs/V34-PATCH-pendencia-tipo-prazo.md` (Mudança 1, Bloco A).

Valores possíveis:
- `compromisso_equipe` — equipe escreveu E `planejou_acao=true`
- `cobranca_mentee` — equipe escreveu E `pediu_material/pediu_call=true`
- `duvida` — mentee escreveu E `eh_pergunta_real=true`
- `solicitacao_mentee` — mentee escreveu E `pediu_material/pediu_call=true`
- `bloqueio` — mentee escreveu E `mencionou_dificuldade OR demonstrou_travamento=true`
- `NULL` — não é pendência

**Acompanha migration:** `supabase/migrations/20260514000000_pendencia_tipo_e_prazo.sql` adiciona as colunas + atualiza `vw_god_pendencias` + recria `fn_god_alerts` (dropada pela view com CASCADE) + função `backfill_pendencia_tipo_30d()` que aplica a mesma regex em Postgres pro histórico.

## Novo desenho de F2.2 — extração de prazo, não regex paralela

O que sobra de útil da F2.2 original é UMA capacidade que o regex atual não tem: **extrair o PRAZO declarado na mensagem**. Hoje detecta "vou mandar" mas perde "até sexta". Patch em `V34-PATCH-pendencia-tipo-prazo.md` (Mudança 1, Bloco B) com função `extrairPrazoDias()` que cobre:

- `agora` / `hoje` / `urgente` → 0
- `amanhã` → 1, `depois de amanhã` → 2
- `em N dias/horas/semanas` → N (ou N*7)
- `daqui a N...` → idem
- `até segunda/terça/...` → próxima ocorrência do dia da semana
- `essa semana` → 5, `semana que vem` → 10, `esse mês` → 20

Resultado escrito no campo novo `prazo_estimado_dias` (INTEGER). View `vw_god_pendencias` expõe `prazo_data` (calculada) + `prazo_estourado` (boolean).

**Sem trigger Postgres. Sem blocklist.** Tudo no mesmo lugar onde a regex já vive.

## F2.3 continua válida (resolução robusta)

Auto-resolve via trigger Postgres quando mentee responde — não muda. Independe do v34.

## F3.1 simplificada — consome `pendencia_tipo` direto

O endpoint `/api/clickup/create-task-from-pendencia` agora não roda heurística nenhuma. Só varre `WHERE pendencia_tipo='compromisso_equipe' AND clickup_task_id IS NULL` (campo novo em `pendencia_clickup_sync`) e cria a task. Roteamento por `consultor_responsavel` continua igual.

## Novo plano de execução (sobrescreve o roadmap original)

| Marco | Tarefa | Onde | Esforço |
|---|---|---|---|
| **M1 — Fundação (~6h, semana 19/05)** | | | |
| | Aplicar migration `20260514000000_pendencia_tipo_e_prazo.sql` em prod | Supabase | 30min |
| | Aplicar `V34-PATCH-pendencia-tipo-prazo.md` no workflow v34 (UI n8n) | n8n prod | 1h |
| | Smoke test 6 casos (lista em V34-PATCH § Smoke Test) | manual | 1h |
| | F1.1 — adicionar filtro "Sem Mensagens 7d+/14d+" no dashboard | Spalla frontend | 1h |
| | F1.2 — auditoria de filtros + e2e smoke | Spalla frontend + tests | 2h |
| | Frontend: sub-filtros `pendencia_tipo` no painel WA Pendências | Spalla frontend | 1.5h |
| **DoD M1:** Hugo segunda 19/05 vê 3 abas no painel (Dúvidas / Compromissos / Cobranças) e filtro "Sem Mensagens 7d+" funcionando. | | | |
| **M2 — Backfill + Auditoria (~3h, ainda na semana 19/05)** | | | |
| | Após 24h de v34 patched rodando, executar `SELECT * FROM backfill_pendencia_tipo_30d();` | DB | 5min |
| | Validar precisão: amostragem de 50 linhas, marcar % errado | manual | 2h |
| | Ajustar regex no v34 se precisão <80% (iterar) | n8n prod | variável |
| **DoD M2:** histórico 30d com `pendencia_tipo` preenchido, precisão >80% via amostragem. | | | |
| **M3 — Resolução Robusta (~6h, semana 26/05)** | | | |
| | F2.3 — trigger auto-resolve pendência quando mentee responde | Spalla DB | 4h |
| | Telemetria `pendencias_auto_resolvidas_24h` | Spalla DB + dashboard | 2h |
| **M4 — ClickUp Bridge (~14h, semana 02/06)** | | | |
| | F3.1 — endpoint `/api/clickup/create-task-from-pendencia` + tabela `pendencia_clickup_sync` | Spalla backend | 4h |
| | F3.1 — cron 5min varre compromissos sem task ClickUp | Spalla backend | 3h |
| | F3.3 — botão manual "→ ClickUp" no painel WA Pendências | Spalla frontend | 4h |
| | Rollout canary N2 only | ops | 3h |
| **M5 — Bidirecional + Rollout (~8h, semana 09/06)** | | | |
| | F3.2 — webhook ClickUp `taskStatusUpdated` → fecha pendência Spalla | Spalla backend | 4h |
| | F3.2 — sync inverso (pendência resolvida → fecha task ClickUp) | Spalla backend | 2h |
| | Rollout N1 + dashboard `vw_god_pendencias_health` | ops + DB | 2h |

## Limites conhecidos da v1 (registrar pra evolução futura)

1. **Áudio sem transcrição = pendência perdida.** Equipe da Case manda muito áudio. Hoje o classifier roda em `content` vazio → `pendencia_tipo=null`. **Próximo PRD deve cobrir prioridade de transcrição pré-classifier** (Whisper local Mac mini Tailscale antes do node classifier no v34).
2. **`planejou_acao` da equipe pode pegar falsos positivos** ("a Lara disse que vai mandar"). Aceitável em v1; vira blocklist se virar barulho.
3. **Múltiplos compromissos numa mensagem** ("vou mandar dossiê amanhã E funil sexta") → 1 pendência só. Pra split em N, exige LLM — fora do escopo.
4. **Regex de prazo não cobre datas absolutas** ("dia 15", "15/05"). Equipe quase nunca usa esse formato, mas marcamos como gap pra eventual sprint futura.

## Pendência (aguardando do Kaique)

- **Workflow Qwen/Llama local Mac mini Tailscale** — Kaique mencionou ter um workflow paralelo que classifica via LLM local. Vale ver antes de mexer no v34 pra confirmar que não dupliquei trabalho que já rola lá. Se for caso, F2.1 pode mover pra LLM (precisão maior) e regex vira fallback offline.

## Artefatos gerados nesta revisão

- `supabase/migrations/20260514000000_pendencia_tipo_e_prazo.sql` — colunas + view + função backfill
- `docs/V34-PATCH-pendencia-tipo-prazo.md` — diff exato pro n8n (aplicar via UI)
- Esta seção do PRD

---

# CORREÇÃO 2026-05-13 (escopo F3: Spalla, não ClickUp)

> **Esta seção sobrescreve TODA a Frente 3 do PRD original.** Erro de interpretação: "QCAP" no áudio do Kaique foi interpretado como "ClickUp" por inferência incorreta. Era **Spalla** — `god_tasks` interno, página `/tasks` que já existe.

## Por que a versão ClickUp caiu

`god_tasks` já tem tudo:
- INSERT direto via supabase-js (11+ pontos no frontend usam o padrão hoje)
- Vinculação a mentorado (`mentorado_id`, `mentorado_nome`)
- Tipo de tarefa (`tipo='follow_up'` já existe)
- Prazo (`data_fim`)
- Responsável, status, tags, fonte
- Já tem `follow_up_group_jid` pra linkar com grupo WhatsApp
- Já tem auto-resolução (`follow_up_responded_at`) implementada em `_resolvePendingFollowups` (`11-APP-app.js:4450`)

Página `/tasks` (board unificado 3 colunas — PR #322) renderiza tudo. Consultor responsável já filtra via `responsavel` no card do mentorado.

**Frente 3 original (~22h, webhook bidirecional ClickUp, tabela log de sync, cron de retry, custom_item_id, fuzzy match de list) sai inteira do escopo.**

## F3 simplificada — 3 stories, ~4h totais

### F3.1' — Trigger Postgres: compromisso detectado → god_tasks

**Como** classifier do v34
**Quando** marca `pendencia_tipo='compromisso_equipe'` em `interacoes_mentoria`
**Quero** que apareça automaticamente como tarefa pendente no `/tasks` do consultor responsável

**Acceptance:**
- Trigger `AFTER INSERT ON interacoes_mentoria` chama função `fn_create_task_from_compromisso(NEW)`
- Função:
  1. `RETURN` se `NEW.pendencia_tipo != 'compromisso_equipe'` (no-op)
  2. Busca `consultor_responsavel` em `mentorados WHERE id=NEW.mentorado_id`
  3. Calcula `data_fim`: se `NEW.prazo_estimado_dias IS NOT NULL`, usa `NEW.created_at::date + NEW.prazo_estimado_dias`; senão `+3 dias` default
  4. `INSERT INTO god_tasks` com:
     ```
     titulo: 'Combinado: ' || LEFT(NEW.conteudo, 60)
     descricao: 'Detectado via WhatsApp em ' || formatado + quote da msg
     tipo: 'follow_up'
     prioridade: NEW.prioridade
     responsavel: consultor_responsavel
     mentorado_id: NEW.mentorado_id
     mentorado_nome: (nome via join)
     tags: ['combinado', 'auto']
     data_fim: data_fim_calculada
     status: 'pendente'
     fonte: 'pendencia_auto'
     follow_up_group_jid: NEW.chat_id
     interacao_id_origem: NEW.id   ← campo novo em god_tasks
     ```
- Coluna nova: `god_tasks.interacao_id_origem UUID NULL` — link de volta pra mensagem que gerou
- **Dedup:** se já existe `god_tasks WHERE interacao_id_origem=NEW.id`, no-op (evita duplicação se trigger rodar 2x)

**Esforço:** 2h (migration + trigger SQL).

### F3.2' — Resolução bidirecional dentro do Spalla

**Como** consultor
**Quando** marco a task como concluída no `/tasks`
**Quero** que a pendência original em `interacoes_mentoria` também feche

**E vice-versa:** quando mentee responde no WhatsApp resolvendo a pendência, a task no `/tasks` fecha sozinha.

**Acceptance:**
- Trigger `AFTER UPDATE OF status ON god_tasks` chama `fn_propagate_task_resolution(NEW, OLD)`:
  - Se `OLD.status != 'concluida' AND NEW.status = 'concluida' AND NEW.interacao_id_origem IS NOT NULL`:
    - `UPDATE interacoes_mentoria SET respondido=true, respondido_em=NOW() WHERE id=NEW.interacao_id_origem`
- Direção reversa: `_resolvePendingFollowups` (`11-APP-app.js:4450`) já fecha task quando mentee responde — só precisa estender pra:
  - Quando marca task fechada, também: `UPDATE interacoes_mentoria SET respondido=true WHERE id=task.interacao_id_origem`
- **Sem loop infinito:** trigger só dispara em transição (`OLD.status != NEW.status`); UPDATE de `respondido` em `interacoes_mentoria` não tem trigger que volta pra `god_tasks`.

**Esforço:** 1.5h (1 trigger SQL + ~10 linhas em `_resolvePendingFollowups`).

### F3.3' — Botão "Criar tarefa" no painel WA Pendências

**Como** Heitor
**Quando** vejo uma pendência manualmente no painel e quero criá-la como tarefa mesmo que o classifier não tenha marcado
**Quero** botão direto sem ter que abrir o card do mentorado

**Acceptance:**
- Botão `→ Tarefa` no card de cada item do painel WA Pendências (`10-APP-index.html:1854+`)
- Click abre o modal de criação de tarefa já existente, pré-preenchido com:
  - `titulo`: "Combinado: {primeiros 60 chars da msg}"
  - `mentorado_id`/`nome`: da pendência
  - `tipo`: 'follow_up'
  - `tags`: ['combinado', 'manual']
  - `interacao_id_origem`: ID da pendência
  - `responsavel`: consultor_responsavel do mentorado (editável)
  - `data_fim`: hoje + 3 dias (editável)
- Submit usa o `INSERT god_tasks` que já existe — sem código novo de backend
- Após criar: badge "✓ tarefa criada" no card da pendência

**Esforço:** ~30min (frontend puro, reaproveita componente existente).

## Plano de execução revisado

Substitui os marcos M4 e M5 do roadmap anterior:

| Marco | Tarefa | Esforço |
|---|---|---|
| **M4' — Compromisso → Tarefa (~4h, semana 02/06)** | | |
| | Migration: `ADD COLUMN god_tasks.interacao_id_origem UUID` | 15min |
| | Trigger + função `fn_create_task_from_compromisso` | 1.5h |
| | Trigger + função `fn_propagate_task_resolution` | 1h |
| | Estender `_resolvePendingFollowups` pra UPDATE em `interacoes_mentoria` | 30min |
| | Botão "→ Tarefa" no painel WA Pendências | 30min |
| | Smoke: criar pendência teste, ver task aparecer em `/tasks`; fechar task, ver pendência fechar | 30min |
| **DoD:** Equipe escreve "te mando amanhã" no grupo → 5min depois, tarefa "Combinado: te mando amanhã" aparece em `/tasks` do consultor com prazo +1d. Marca concluída → pendência some do painel WA. | | |

**Marco 5 (rollout N1 + bidirecional ClickUp) sai inteiro do escopo.** Já é tudo Spalla-only, não há rollout em fases necessário — ou liga pra todos ou não liga.

## Artefatos a gerar (próxima rodada)

Quando rodar M4':
- `supabase/migrations/20260602000000_god_tasks_from_compromisso.sql` — coluna + 2 triggers + 2 funções
- Edit em `app/frontend/11-APP-app.js:4450+` (`_resolvePendingFollowups`)
- Edit em `app/frontend/10-APP-index.html` (botão no painel WA Pendências)

## O que dispensei nesta correção (não fazer)

- ❌ Endpoint `/api/clickup/create-task-from-pendencia`
- ❌ Tabela `pendencia_clickup_sync`
- ❌ Webhook ClickUp `taskStatusUpdated` configurado no folder Mentorados
- ❌ Cron 5min de reconciliação
- ❌ Rollout canary N2 only (não tem necessidade — tudo Spalla)
- ❌ Custom field `interacao_id` na task ClickUp
- ❌ Fuzzy match de list ClickUp (já existe pra milestone de call, irrelevante aqui)

**Tudo isso era trabalho real e bom — mas resolvendo um problema que não existia.** Lição: confirmar termos de áudio do briefing antes de inflar escopo.
