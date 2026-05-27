# QA Gate — E0.S6 · `apply_task_snapshot` core (PREVIEW)

- **Gate ID:** QA-GATE-CLICKUP-MIRROR-E0.S6-2026-05-26
- **Story:** E0.S6 — função compartilhada webhook + bootstrap + reconcile
- **Tipo:** **Preview-gate** (gate de pré-implementação sobre o design da story)
- **Reviewer:** Quinn (aiox-qa)
- **Data:** 2026-05-27
- **Branch atual:** `feature/e0-s5-clickup-client`
- **Decisão:** **NEEDS_WORK** — 5 issues de design precisam ser endereçados na story **antes** do @dev começar

---

## 0. Aviso de escopo (permission to fail)

O caminho `docs/stories/STORY-CLICKUP-MIRROR-E0.S6-apply-task-snapshot.md` **não existe** no repo (verificado em `feature/e0-s5-clickup-client`, `docs/clickup-mirror-iniciativa`, working tree + stash). A SPEC v2 (§§3, 4.2, 5.2) menciona `apply_task_snapshot(t, source)` como contrato e o épico E0 lista S6 como story planejada, mas o **arquivo de story ainda não foi escrito** por `@sm`. Este gate, portanto, valida o **design implícito** que a SPEC + épico E0 + ClickUpClient (S5) descrevem, e antecipa issues que devem virar AC explícitos na story.

Itens marcados como "[STORY]" são correções/adições que o `@sm` precisa incorporar no arquivo de story quando criá-lo. Itens "[DEV]" são para o `@dev` durante implementação.

---

## 1. Validação dos pontos críticos passados pelo lead

### 1.1 Idempotência real (3× = mesmo estado)
- **Design diz:** SPEC §12.1 ("`apply_task_snapshot` idempotente — chamar 3× = mesmo estado final"). §4.3 reforça: "Rodar `bootstrap-full` 2× consecutivas produz mesmo estado final" via `ON CONFLICT DO UPDATE`.
- **AC10 testa?** SPEC §12.1 menciona o teste, mas como a story ainda não existe, **não há AC numerado AC10 confirmado**. O épico E0 §5 lista AC-E0.1..6, **nenhum cobre explicitamente "3× = mesmo estado para apply_task_snapshot a nível de função"** — só AC-E0.2 cobre 2× a nível de bootstrap-full, que é granularidade diferente.
- **Veredito:** **NEEDS_WORK** — falta AC explícito.
- **[STORY] Fix:** adicionar AC-E0.S6.X "Chamar `apply_task_snapshot(t, source='webhook')` 3× consecutivas com mesmo `t` deixa contagens de assignees/tags/custom_fields/comments iguais ao snapshot único e não cria linhas duplicadas em `god_task_activity_log`". Esse 3× tem que estar em pytest, não só doc.

### 1.2 Diff de assignees (SELECT atuais → set ops → DELETE missing + INSERT new)
- **Design diz:** SPEC §3.3 mapeia `taskAssigneeUpdated` → `god_task_assignees diff`. Schema (`PRIMARY KEY (task_id, member_id, role)`) permite o algoritmo set-based.
- **Algoritmo proposto está correto?** Em princípio sim, mas tem **3 buracos** que a story precisa fechar:
  1. **`role`:** schema separa `assignee` vs `watcher`. ClickUp payload manda `assignees` E `watchers` em campos distintos. Se o diff misturar os dois numa única operação set, vai deletar watchers ao atualizar assignees (ou vice-versa). **O diff tem que ser por `(task_id, role)` separadamente** — duas operações set.
  2. **FK `member_id → spalla_members(id)`:** se um assignee novo veio no payload mas o `member_id` ClickUp ainda não existe em `spalla_members` (membro recém-criado no ClickUp, member-creation event ainda não chegou), o INSERT falha 23503. Story precisa decidir: (a) auto-criar membro stub, (b) pular silenciosamente + logar, (c) falhar a aplicação inteira. Recomendo **(b) + log estruturado em `outcome=partial`** com lista de membros pulados.
  3. **Race:** se 2 webhooks `taskAssigneeUpdated` chegam concorrentemente, dois `SELECT atuais` simultâneos podem ler o mesmo estado e ambos emitirem DELETE+INSERT, resultando em estado intermediário. Mitigação: **lock pessimista por `task_id`** (SELECT FOR UPDATE em god_tasks na transação) OU usar **UPSERT por linha + DELETE WHERE NOT IN (set novo)** dentro de uma única transação Supabase. Stdlib-only + PostgREST não tem transação multi-statement nativa — vai ter que ser via RPC, ou aceitar a janela.
- **Veredito:** **NEEDS_WORK** nos três pontos.
- **[STORY] Fix:** AC novo cobrindo cada um dos 3 buracos. Decisão explícita sobre race (item 3 é a mais arriscada — recomendo aceitar a janela na v1 + documentar como known limitation, com webhook de retry/reconcile pegando o estado final).

### 1.3 UPSERT em `god_tasks` via `?on_conflict=operon_id`
- **Confirmado em PR #714:** OK, `operon_id` é UNIQUE. Sem objeção schematicamente.
- **PostgREST aceita `Prefer: resolution=merge-duplicates`?** Sim — é o header padrão dele pra upsert (`POST ?on_conflict=col` + esse Prefer). Risco mencionado na story (que ainda não existe) procede mas é mitigável:
  - **O helper `supabase_request` atual ENVIA `Prefer: return=representation` HARDCODED** (linha 1373 de `14-APP-server.py`). Não tem parâmetro pra customizar. **Se `apply_task_snapshot` precisar passar `Prefer: resolution=merge-duplicates,return=representation`, vai precisar:**
    - Opção A (preferida pelo padrão já existente no código — linhas 807-814 + 7035 fazem `http.client` raw, bypassando `supabase_request`): emitir a request UPSERT direto via `http.client` com o Prefer customizado.
    - Opção B: estender `supabase_request(..., extra_prefer=None)` aditivamente — preserva contrato existente, mais limpo, mas exige edit no helper compartilhado (risco brownfield).
- **Veredito:** **WARN** — story precisa decidir A vs B antes do @dev escrever.
- **[STORY] Fix:** seção "Decisões técnicas" com a escolha. Recomendo **B** porque já tem 2 chamadas no codebase emitindo Prefer customizado via http.client direto (cron_calendar_sync_log + wa_groups) — extender o helper centraliza e elimina dívida; o risco de regressão é baixo porque é parâmetro opcional default-None.

### 1.4 Custom field DEF antes do VALUE
- **Design diz:** SPEC §3.3 — handler `task_custom_field` faz upsert em `god_task_field_values`, com nota "(+ `field_defs` se novo)".
- **Payload do webhook tem schema da def?** **Parcialmente.** O payload de `taskCustomFieldUpdated` da ClickUp inclui o objeto `custom_field` inteiro (id, name, type, type_config) na maioria dos eventos, mas **NÃO sempre** — em particular `taskUpdated` e snapshots de bootstrap trazem só `id` + `value`. A SPEC não diferencia.
- **Veredito:** **NEEDS_WORK** — comportamento ambíguo em caminho-quente.
- **[STORY] Fix:** decisão explícita: "se o payload não tem `type` do field e a def não existe em `god_task_field_defs`, **fazer GET `clickup.list_custom_fields(list_id)` da lista da task pra hidratar a def antes do upsert do value**. Custo: +1 chamada GET por field novo (raro), aceitável. Idempotente porque o GET é cacheável por (list_id, field_id)". Adicionar AC.

### 1.5 `webhook_version` increment só pra `source='webhook'`
- **Design diz (story implícita):** sim, só webhook incrementa.
- **Reconcile e bootstrap também fazem mutações reais** — argumento válido pra incrementar tudo, mas:
  - A coluna serve pra **detectar replay/race no caminho webhook** (CompareAndSwap optimista no futuro). Reconcile já é convergente por definição, não precisa CAS. Bootstrap roda em janela exclusiva (D-6).
  - Se reconcile incrementar, o contador "infla" durante a janela domingo 03:00 (full mode) e perde sinal.
- **Veredito:** **PASS** — decisão correta, mas a story tem que **documentar o racional**, senão o próximo dev acha bug.
- **[STORY] Fix:** seção "Decisões técnicas" com o racional + AC negativo "AC: `apply_task_snapshot(t, source='reconcile')` NÃO altera `webhook_version` da task".

### 1.6 `_resolve_mentorado_id = None` na v1
- **Design:** sim, stub que retorna None. Implementação real fica pra E1+ (linkar task → mentorado via folder/list mapping).
- **Não bloqueia?** Confirmado **não bloqueia**:
  - `god_tasks.mentorado_id` já é NULLABLE no schema atual (verificado por uso em PRs anteriores)
  - As views/queries que tocam mentorado_id já tratam NULL (LEFT JOIN, COALESCE)
  - Mariza não precisa do filtro por mentorado no dia 1 do espelho
- **Veredito:** **PASS** — stub aceitável.
- **[STORY] Fix:** AC mínimo "AC: `_resolve_mentorado_id(task)` retorna None na v1 e `god_tasks.mentorado_id` é gravada como NULL; teste cobre que não levanta exceção". Apontar issue de follow-up explícita (referenciar épico E1/E2).

### 1.7 `dry_run=true` real (não escreve nada — mock testa contagem)
- **Design diz:** SPEC §4.5 — dry_run de bootstrap retorna contagens previstas sem escrever.
- **Em `apply_task_snapshot(t, dry_run=True)`:** a função precisa ter o param e retornar um **dict de contagens previstas** `{tasks: 1, assignees_to_insert: N, assignees_to_delete: M, tags_to_add: P, field_values_to_upsert: Q, ...}` sem chamar `supabase_request` POST/PATCH/DELETE. Os SELECTs de estado atual podem rodar (são reads).
- **Mock testa contagem?** **Não há AC** cobrindo isso ainda.
- **Veredito:** **NEEDS_WORK**.
- **[STORY] Fix:** AC "AC: `apply_task_snapshot(t, dry_run=True)` retorna dict com 6 contadores e não emite nenhuma chamada de escrita (mock de `_supa_fn` registra zero POST/PATCH/DELETE)". Esse é o teste-mestre que valida injeção de dependência.

### 1.8 source enum (4 valores) — outros raise ValueError
- **Design (épico E0):** `source ∈ {webhook, reconcile, bootstrap, manual}` (mesmo CHECK constraint de `god_task_activity_log.source` no SPEC §2.2).
- **Outros raise?** Precisa estar nos AC e na assinatura.
- **Veredito:** **PASS** com nota.
- **[STORY] Fix:** AC "AC: `source` fora do enum levanta `ValueError` ANTES de qualquer chamada Supabase ou ClickUp; teste cobre 'invalid'".

### 1.9 `supabase_request` aceita `Prefer: resolution=merge-duplicates`?
- **Verificação direta** (lido `14-APP-server.py:1362-1439`):
  - Helper monta `headers` com `Prefer: return=representation` HARDCODED. **Não há parâmetro pra adicionar/sobrescrever.**
  - Story está correta ao listar isso como risco. Ver §1.3 acima — decisão A (bypassar) ou B (estender helper) precisa estar na story.
- **Veredito:** **NEEDS_WORK** — bloqueio prático real.
- **[STORY] Fix:** ver §1.3.

---

## 2. Issues novos descobertos no review

### I-S6-01 — Diff de tags M:N (catálogo + relations) NÃO está no design
- **Schema real:** `god_task_tags` (catálogo, id+nome+cor) + `god_task_tag_relations` (task↔tag). Confirmado em `supabase/migrations/20260323210000_*` e `20260324120000_*`.
- **SPEC §2.1 estende `god_task_tags` com `clickup_tag_name`** — sugere que catálogo é **chaveado por nome** (ClickUp não dá ID estável de tag — tags são strings).
- **Buraco no design:** o handler `task_tag_changed` na SPEC §3.3 diz `god_task_tag_relations diff` mas **não fala do upsert do catálogo `god_task_tags`**. Apply_task_snapshot vai ter que:
  1. Para cada tag no payload (lista de strings), garantir que existe em `god_task_tags` (upsert por nome). Como `god_task_tags.id` é UUID (assumo), precisa SELECT-then-INSERT ou usar `ON CONFLICT (clickup_tag_name)` — exige UNIQUE em `clickup_tag_name`, que **não está garantido na SPEC** (só `ADD COLUMN`).
  2. Diff em `god_task_tag_relations` por `(task_id, tag_id)`.
- **Severidade:** **CRITICAL** — sem isso, tags não funcionam ou criam duplicatas no catálogo.
- **[STORY] Fix:** AC explícito + decisão schemática: adicionar `CREATE UNIQUE INDEX ON god_task_tags(clickup_tag_name) WHERE clickup_tag_name IS NOT NULL` na S2 ou em uma migration de complemento da S6. Confirmar com @sm/@dev se já existe no clickup_tag_name (não vi UNIQUE explícito na SPEC §2.1).

### I-S6-02 — Webhook `taskCreated` para task SEM `operon_id` correspondente
- **Cenário:** taskCreated chega. SPEC §3.2 passo 6: `SELECT id FROM god_tasks WHERE operon_id = task_id` retorna nada. SPEC diz "handler decide".
- **`apply_task_snapshot` é a função compartilhada** — ela precisa **decidir** (INSERT novo `god_tasks` com `operon_id=task_id` e tudo derivado do payload). Não está claro na SPEC se essa lógica fica em `apply_task_snapshot` ou no handler `task_created` wrapper.
- **Severidade:** **HIGH** — define se a função é "update-only" ou "upsert-or-insert".
- **[STORY] Fix:** decisão explícita: **`apply_task_snapshot` é UPSERT** (cria se não existir) — coerente com bootstrap que recebe 5k tasks novas. Caminho webhook `taskCreated` vira: chamar `apply_task_snapshot(payload_task, source='webhook')` direto, idêntico ao `taskUpdated`. Isso colapsa 2 handlers em 1 e maximiza idempotência. Vale escrever AC explícito.

### I-S6-03 — Race condition entre 2 webhooks da mesma task em rápida sucessão
- **Cenário:** webhook 1 (taskAssigneeUpdated) chega 100ms antes de webhook 2 (taskCommentPosted). Ambos disparam apply_task_snapshot na mesma task.
- **SPEC §3.2 garante dedupe por `event_id`** (passo 5, INSERT em activity_log com UNIQUE constraint). Mas dedupe é por evento ≠ por task. Dois eventos diferentes da mesma task rodam concorrentemente.
- **Risco:** `god_tasks.webhook_version` incrementa em race; valores intermediários de assignees aparecem; `last_event_id` pode ficar com evento "mais antigo" se ordem de write inverter.
- **Severidade:** **MEDIUM** — janela é pequena, autocorreção via reconcile 15min, mas observabilidade fica enganosa.
- **[STORY] Fix:** opções:
  - (a) **Aceitar a janela na v1** (recomendado): documenta como known limitation. Reconcile 15min limpa. Adicionar nota no Runbook.
  - (b) `webhook_version` via `UPDATE ... SET webhook_version = webhook_version + 1 ... WHERE webhook_version = $expected` — CAS leve. Se falha, retry com novo SELECT. Custo: +1 round trip por update conflitante.
- AC mínimo: "AC: `last_event_id` é a do último evento processado vencedor da race (não há garantia de ordem temporal estrita na v1)" — documenta o comportamento real, não promete o que não cumpre.

### I-S6-04 — Performance: 1 apply faz quantas queries Supabase? (Bootstrap 5k tasks)
- **Cálculo conservador por task:**
  - 1× UPSERT god_tasks (POST `?on_conflict=operon_id`)
  - 2× SELECT current assignees+watchers (por role)
  - 2× DELETE (set diff) + 2× INSERT/UPSERT (1 por role, batch)
  - 1× SELECT current tag_relations + 1 SELECT/UPSERT catalog + 1 DELETE + 1 INSERT batch
  - 1× SELECT current field_values + 1× UPSERT (eventualmente N para fields novos = +1 GET ClickUp + 1 INSERT field_def)
  - = **8-15 queries por task** em caso típico (sem custom fields novos).
- **Bootstrap 5k tasks = 40k-75k queries Supabase** + comments + time entries.
- **PostgREST + Supabase Case:** confortável em 200-500 req/s. 40k queries = ~80-200s de query time puro. Somar latência rede (~30ms/query) = **20-40min só pra apply** das tasks. Bate com RNF-3 (≤2h) **com folga curta**.
- **Veredito:** **WARN** — viável mas frágil. Otimizações que a story precisa considerar:
  - **Bulk-fetch assignees/tags atuais** em chunks de N tasks (SELECT WHERE task_id IN (...)) durante bootstrap — reduz 2*5000 reads pra 5000/N. Aceitável se `apply_task_snapshot` aceitar um `_prefetched_state` opcional injetável (não obrigatório, mas habilita o otimizador).
  - **Batch INSERT/UPSERT** de assignees agrupando por POST quando bootstrap chama em loop (não 1-por-1).
- **[STORY] Fix:** AC NFR "AC: bootstrap-full de 5k tasks completa em ≤90min em ambiente de staging com workspace fixture" + adicionar tarefa de **perf budget instrumentado** (log estruturado por apply: nQueries, durationMs) pra @devops poder medir em produção.

### I-S6-05 — Source `manual`: quem chama?
- **CHECK constraint** em `god_task_activity_log.source` lista 4 valores: webhook, reconcile, bootstrap, manual.
- **`manual` é mencionado no enum mas nenhum caller óbvio existe.** Provavelmente reservado pro endpoint `/api/admin/clickup/replay/{event_id}` (SPEC §15) que reprocessa eventos com erro.
- **Severidade:** **LOW** — não bloqueia, mas vale story documentar.
- **[STORY] Fix:** comentário no código + AC mínimo "AC: source='manual' é aceito (não levanta ValueError) e percorre mesmo caminho de webhook, exceto que NÃO incrementa webhook_version".

---

## 3. Aderência às lições do lead (sessão preview-gate)

| # | Lição | Aderência no design |
|---|-------|---------------------|
| 1 | Python stdlib-only | **PASS** — S5 (ClickUpClient) usa só urllib/json/threading. S6 deve seguir mesmo padrão. **[STORY]** explicitar restrição. |
| 2 | PR push direto upstream | **N/A pra gate** — instrução de @devops/@dev. |
| 3 | ACs em pytest | **NEEDS_WORK** — testes mencionados na SPEC §12 mas a story ainda não traduziu em ACs pytest-runnable. Ver §1.1 e §1.7. |
| 4 | Dependency injection `_supa_fn` | **PASS no design** — lead já anteciu. **[STORY]** assinatura: `apply_task_snapshot(task, source, dry_run=False, _supa_fn=supabase_request, _clickup_fn=None)`. `_clickup_fn` pra hidratar field_defs (§1.4). |
| 5 | PostgREST UPSERT Prefer + on_conflict | **PASS na intenção, NEEDS_WORK na execução** — helper não suporta nativamente. Ver §1.3 e §1.9. |

---

## 4. Matriz de issues consolidada

| ID | Severidade | Onde | Resumo | Owner |
|----|------------|------|--------|-------|
| I-S6-01 | **CRITICAL** | design | Diff de tags M:N + UNIQUE em clickup_tag_name | @sm + @dev |
| I-S6-02 | **HIGH** | design | apply é UPSERT-or-INSERT (decisão explícita) | @sm |
| §1.2 (3 buracos) | **HIGH** | design | role-separation, FK miss, race no diff assignees | @sm + @dev |
| §1.3 + §1.9 | **HIGH** | impl | Helper `supabase_request` precisa aceitar Prefer custom (opção B) | @dev |
| §1.4 | **MEDIUM** | design | Hidratação field_def quando payload sem schema | @sm + @dev |
| §1.7 | **MEDIUM** | tests | AC pytest dry_run (zero writes via mock) | @sm |
| §1.1 | **MEDIUM** | tests | AC pytest idempotência 3× | @sm |
| I-S6-03 | **MEDIUM** | design | Race entre 2 webhooks mesma task — escolher (a) ou (b) | @sm |
| I-S6-04 | **WARN** | perf | Perf budget bootstrap 5k tasks + instrumentação | @dev + @devops |
| §1.5 | **LOW** | docs | Racional webhook_version só pra source=webhook | @sm |
| §1.6 | **LOW** | follow-up | Stub `_resolve_mentorado_id` + issue follow-up E1+ | @sm |
| §1.8 | **LOW** | tests | AC ValueError pra source inválido | @sm |
| I-S6-05 | **LOW** | docs | Documentar source=manual + caller futuro | @sm |

**Críticos (devem bloquear @dev arrancar):** I-S6-01, I-S6-02, §1.2 buracos, §1.3/§1.9.

---

## 5. Decisão de gate

**NEEDS_WORK.**

A story E0.S6, **antes de ser implementada**, precisa:

1. **Ser criada como arquivo** em `docs/stories/STORY-CLICKUP-MIRROR-E0.S6-apply-task-snapshot.md` (não existe no repo hoje).
2. Incorporar os fixes "[STORY]" acima como AC numerados explícitos (esperar ~14-16 ACs entre funcionais e NFR).
3. Decidir e documentar os 4 pontos críticos:
   - Schema: UNIQUE em `god_task_tags.clickup_tag_name` (I-S6-01).
   - Função: UPSERT-or-INSERT, não update-only (I-S6-02).
   - Helper: estender `supabase_request` com `extra_prefer=None` (Opção B, §1.3).
   - Race: aceitar janela na v1 + documentar como known limitation (I-S6-03 opção a).

Quando esses 4 estiverem fechados na story + ACs cobrindo os 13 itens da matriz, o gate vira **APPROVED para implementação**.

**Não há código de S6 a revisar** — `app/backend/clickup_apply.py` não existe ainda. Próximo gate (post-implementação) vai validar: idempotência real em pytest, perf budget bootstrap, e contrato `_supa_fn`/`_clickup_fn` injetável.

---

## 6. Restrições respeitadas

- Não modifiquei nenhum arquivo de aplicação.
- Não toquei na story (não existe; quem cria é @sm).
- Não fiz commit/PR.
- Output em pt-BR, permission to fail aplicada (declarei explicitamente "story não existe" em §0 em vez de inventar).
