---
id: QA-GATE-CLICKUP-MIRROR-E0.S1-2026-05-26
story: E0.S1 (STORY-CLICKUP-MIRROR-E0.S1-migration-extensions.md)
epic: EPIC-CLICKUP-MIRROR-E0-2026-05-26
iniciativa: ClickUp → Spalla Mirror 100% (One-Way Passive)
data: 2026-05-26
autor: Quinn (aiox-qa)
tipo: pre-dev gate (draft review — dev ainda não tocou em código)
decisao: CONCERNS
---

# QA Gate Pré-Dev — Story E0.S1

## QA Gate Decision: **CONCERNS**

Não é PASS porque encontrei 4 issues HIGH que vão fazer o dev tropeçar em prod (ou pior, em silêncio). Não é FAIL porque a espinha da story está sólida: AC binários, DDL canônico no SPEC, rollback executável, idempotência declarada. Issues são corrigíveis em ≤30min pelo SM antes de liberar para o @dev.

## Resumo executivo

A story E0.S1 está bem estruturada: 8 ACs binários, 12 tasks sequenciais, dev notes brownfield com nuances reais (PostgREST cache, defaults constantes PG11+, índices parciais), rollback explícito por tabela e DoD com 12 checkpoints. O SM acertou em transformar a descoberta do PostgREST schema reload em AC7 explícito.

Porém, **a story foi escrita assumindo que o schema atual é "limpo"**. A inspeção do repo mostra que **3 das 6 tabelas afetadas já têm colunas pré-existentes com nomes ou tipos que colidem sutilmente** com o DDL do SPEC §2.1, e **um dos testes do AC tem typo de coluna** que vai dar erro 42703 na cara do dev. Sem ajustes, o dev vai aplicar `IF NOT EXISTS`, achar que está tudo certo (porque idempotência mascara), e o resultado fica com tipos inconsistentes e índices duplicados.

Issues HIGH endereçáveis em prep menor (SM corrige) — não exigem revisão do SPEC.

## Pontos fortes da story

- **AC binários e testáveis por máquina**: cada AC (1-8) tem query/comando que retorna PASS/FAIL.
- **Rollback completo e explícito**: §Rollback lista DROP COLUMN por tabela, sem assumir que o dev decora; índices caem em cascata com colunas (PG behavior correto).
- **Dev notes brownfield substantivos**: PG11+ default constante (correto), `'[]'::JSONB` cast explícito (já viu esse bug em prod), `NOTIFY pgrst, 'reload schema'` como solução documentada, alerta sobre pasta `supabase/migrations/` vs `sql/migrations/`.
- **DoD distingue commitar vs aplicar prod**: 12 itens cobrem a jornada toda incluindo "PR revisado por @qa antes do merge".
- **Postergação de produção é explícita**: task #10 manda combinar janela com Mariza ANTES de aplicar prod (endereça D-6 do PRD).
- **AC7 (PostgREST reload) tem comando concreto**: `NOTIFY pgrst, 'reload schema';` — não fica em descrição vaga.

## Issues encontrados

| ID | Severidade | Categoria | Issue | Sugestão concreta |
|---|---|---|---|---|
| **Q-1** | **HIGH** | Brownfield/Conflito de schema | **`god_task_subtasks.clickup_id` JÁ EXISTE** desde a migration `20260323210000_subtasks_checklist_dependencies.sql` linha 20, com tipo **`text`** (não `VARCHAR(50)`). O `ADD COLUMN IF NOT EXISTS` no SPEC §2.1 é no-op silencioso, mas o tipo permanece divergente do SPEC. Pior: o índice `idx_subtasks_clickup_id` (linha 35 da migration antiga) **JÁ EXISTE com o mesmo predicate** (`WHERE clickup_id IS NOT NULL`) mas NÃO é UNIQUE. A nova migration tenta criar `idx_god_task_subtasks_clickup_id` UNIQUE no mesmo lugar — vão coexistir 2 índices funcionalmente equivalentes, e o UNIQUE pode falhar se já houver duplicatas no histórico. | A story precisa adicionar uma task explícita: `(a) DROP INDEX IF EXISTS idx_subtasks_clickup_id;` antes do CREATE UNIQUE; `(b)` verificar duplicatas com `SELECT clickup_id, COUNT(*) FROM god_task_subtasks WHERE clickup_id IS NOT NULL GROUP BY 1 HAVING COUNT(*)>1` antes; `(c)` tipo `text` vs `VARCHAR(50)`: aceitar `text` como compatível (PostgreSQL trata equivalentemente) ou fazer `ALTER COLUMN ... TYPE VARCHAR(50)`. SM decide; recomendação: aceitar `text` (mudar tipo gera lock + reescrita). |
| **Q-2** | **HIGH** | Brownfield/Conflito de schema | **`god_task_dependencies` já tem coluna `tipo`** (com CHECK Gantt `finish_to_start`/`start_to_start`/...) desde a mesma migration `20260323210000_subtasks_checklist_dependencies.sql` linha 56. A nova migration adiciona **`dep_type`** com CHECK ClickUp (`blocking`/`waiting_on`). Resultado: tabela vai ficar com **2 colunas de tipo de dependência** rodando em paralelo (uma Gantt-style legacy, outra ClickUp-style). Inserts antigos não populam `dep_type`; webhook ClickUp não popula `tipo`. Isso é gambiarra, não design — mas talvez seja intencional (espelho ClickUp ≠ Gantt local). **A story não documenta a decisão.** | SM/Orion decide: (a) renomear `tipo` legacy para `tipo_gantt` para evitar confusão, ou (b) documentar explicitamente em dev notes que **duas colunas coexistem por design** (`tipo` = Gantt local, `dep_type` = mirror ClickUp), e que `apply_task_snapshot` só popula `dep_type`. Sem essa decisão, o dev fica perdido. |
| **Q-3** | **HIGH** | Test/Bug em script de AC | **Task na linha 116 da story tem typo de coluna**: usa `(task_id, autor, texto)` no `INSERT INTO god_task_comments`, mas a coluna real da tabela (criada em `sql/migrations/07-SQL-god-tasks-schema.sql` linha 55) é **`author`** (inglês), não `autor`. Esse INSERT vai falhar com `column "autor" does not exist` antes mesmo de testar o default de `reactions`. | Corrigir no texto da story: `INSERT INTO public.god_task_comments (task_id, author, texto) VALUES (...)`. Trocar a única ocorrência. |
| **Q-4** | **HIGH** | Test/AC ambíguo (NOT NULL bloqueia o CHECK) | **AC6 + teste do CHECK em `god_task_dependencies` está furado**. A tabela existente exige `task_id NOT NULL` e `depends_on NOT NULL` (linhas 54-55 da migration `20260323210000`). Mas o script de teste da story na linha 257 faz `INSERT INTO public.god_task_dependencies (dep_type) VALUES ('invalid');` — isso vai falhar com **erro 23502 not_null_violation em `task_id`** ANTES de chegar no CHECK do `dep_type`. O dev vai ver o erro errado e pode achar que falhou por outro motivo. AC6 fica "verde" por motivo errado. | Reescrever o teste para passar valores válidos em todas as colunas NOT NULL e violar SÓ o CHECK: `INSERT INTO public.god_task_dependencies (task_id, depends_on, tipo, dep_type) VALUES ('<uuid-valido>', '<uuid-valido>', 'finish_to_start', 'invalid'); -- Esperado: ERROR 23514 check_violation no dep_type`. Idealmente, oferecer um WITH para gerar 2 tasks dummy primeiro. |
| Q-5 | MED | Tasks/Branch flow | Task #11 fala em "Aplicar em produção (`supabase db push --linked` ou via SQL Editor)". **Não há task ou linha mencionando PR cross-fork** (kiaquo981 → case-company), que é o fluxo documentado do repo. Brownfield rule: `git push origin feature/...` direto NÃO virá PR pra develop. DoD linha 287 menciona PR genérico, mas sem instrução de `gh pr create --repo case-company/spalla-dashboard --base develop`. | Adicionar 1 task antes do "aplicar em prod": `git push origin feature/e0-s1-clickup-extensions && gh pr create --repo case-company/spalla-dashboard --base develop --title "..."`. Sem isso, o dev push pro próprio fork e ninguém revisa. |
| Q-6 | MED | Test/Cobertura de bordas | **Falta teste explícito de re-entrância de índices parciais**. `ADD COLUMN IF NOT EXISTS` é provadamente idempotente, mas `CREATE INDEX IF NOT EXISTS` em índices parciais (`WHERE archived = false`, `WHERE clickup_id IS NOT NULL`) — embora suportado desde PG9.5 — depende da expressão WHERE ser idêntica caractere-a-caractere com a existente, senão PG cria um SEGUNDO índice. **Já existe `idx_subtasks_clickup_id` com mesma WHERE — vai colidir (Q-1).** | Adicionar teste no §Requisitos de teste: `SELECT indexname, indexdef FROM pg_indexes WHERE tablename IN (lista das 6 tabelas);` rodando antes e depois — diff deve mostrar exatamente +7 índices novos, nunca duplicados. |
| Q-7 | MED | Dev notes/Janela manutenção | Dev notes recomenda consultar `pg_class.reltuples` antes (linha 161), mas **não declara um threshold concreto nem quem decide**. Se `god_tasks` tiver 80k linhas em prod, dev aplica direto? E se tiver 500k? "Considerar aplicar fora do horário de pico" é vago demais pra brownfield. | Definir threshold: ex. "`reltuples > 200000` → exige janela combinada com Mariza; ≤200k → pode aplicar fora do pico sem janela". Adicionar como AC ou em DoD. |
| Q-8 | LOW | AC granularidade | AC2 lista as colunas mas **não exige conferir TIPOS**. Se o dev acidentalmente trocar `BIGINT` por `INT` em `due_date_ts` (epoch ms em INT estoura em 2038), o AC2 ainda passa porque ele só checa nome+presença. | Estender query do AC2 para `SELECT column_name, data_type, character_maximum_length, column_default FROM information_schema.columns WHERE ...` e comparar contra uma tabela de esperados (já presente no §Requisitos de teste mas separada de AC2). |
| Q-9 | LOW | Rollback/Cobertura | §Rollback dropa colunas em todas as 6 tabelas, mas **não drop explicitamente os índices novos**. PG dropa-os automaticamente em cascata quando a coluna some, o que está correto. Só recomendo adicionar 1 linha de nota: "Os 7 índices novos são dropados em cascata com as colunas — nenhum DROP INDEX manual necessário." | Adicionar nota; sem mudança funcional. |
| Q-10 | LOW | Test/Dependência circular sutil | Task #10 (combinar janela com Mariza) vem ANTES da task #11 (aplicar em prod), mas a task #9 (smoke test em dev) e #5-8 (validação dev) já rodaram. Boa ordenação. Apenas: smoke test em prod (DoD linha 291) **não tem comando** — só "smoke test passou". | Adicionar: smoke test prod = `curl -s {prod}/api/clickup/command-center -o /dev/null -w "%{http_code}"` esperando 200. |
| Q-11 | LOW | Aderência ao SPEC | Story manda "copiar literalmente do SPEC §2.1" (task #3) — **boa prática, evita drift**. Porém, sem chunk inline da DDL na própria story, o dev abrindo só a story na IDE não vê o DDL. Risco: dev distraído escreve "do que lembrava". | Inline o DDL na story em uma seção `<details>` colapsável (markdown), OU adicionar checksum/snippet do início e fim da seção do SPEC pra dev validar que copiou inteiro. |

## Verificações brownfield rodadas

**Comandos efetivamente executados:**

- `ls supabase/migrations/` → 89 arquivos, padrão `YYYYMMDDHHMMSS_*.sql` confirmado. Último arquivo: `20260514030000_fix_uuid_bigint_mismatch.sql`. Próximo timestamp `20260527010000_*` ainda livre.
- `ls sql/migrations/` → 81+ arquivos, padrão `NN-SQL-*.sql`. Confirmado: pasta legada, não aplicada via Supabase CLI (story acerta nesse ponto).
- `grep CREATE TABLE ... god_task*` → confirmou existência das 6 tabelas afetadas:
  - `god_tasks` criada em `sql/migrations/07-SQL-god-tasks-schema.sql`
  - `god_task_subtasks`, `god_task_checklist`, `god_task_comments`, `god_task_handoffs` na mesma 07
  - `god_task_dependencies` em `supabase/migrations/20260323210000_subtasks_checklist_dependencies.sql`
  - `god_task_tags` em `sql/migrations/31-SQL-tags-schema.sql`
- `grep "due_date_ts\|webhook_version\|clickup_status_label\|clickup_list_id\|archived BOOLEAN\|clickup_comment_id\|dep_type"` em todas as migrations → **nenhuma das 30 colunas da story já existe**, EXCETO:
  - `god_task_subtasks.clickup_id` (text) — JÁ EXISTE → **Q-1**
  - `god_task_checklist.assignee` (text) — existe com nome diferente; story adiciona `assignee_id` (compatível semanticamente, não colide).
- `grep "vw_god_tasks_full"` → view `SELECT t.*` existe e foi reconstruída 4× em migrations posteriores. **ADD COLUMN não quebra a view** (PG resolve `t.*` no momento do SELECT; ALTER ADD não bloqueia views). Não há risco aqui.
- `git remote -v` → `origin=kiaquo981`, `upstream=case-company`. Fluxo PR cross-fork confirmado — **Q-5**.
- Versão Postgres do Supabase Case: **não verificável diretamente** sem credenciais. Plataforma Supabase em projetos novos (2024+) usa PG 15.x por default; o projeto Case (`knusqfbvhsqworzyhvip`) é de 2026 e tem migrations recentes usando `BIGSERIAL`, `JSONB`, `gen_random_uuid()` — todos disponíveis em PG 13+. Assumir **PG ≥ 14** é seguro. Default constante sem rewrite (PG ≥ 11) confirmadamente aplicável. **Não-verificável → declarado como assumption**.

## AC × DDL cobertura (matriz)

| DDL (SPEC §2.1) | Coberto por AC? | Observação |
|---|---|---|
| `god_tasks.due_date_ts BIGINT` | AC2 ✅ | Tipo não validado por AC (Q-8) |
| `god_tasks.start_date_ts BIGINT` | AC2 ✅ | idem |
| `god_tasks.time_estimate_ms BIGINT` | AC2 ✅ | idem |
| `god_tasks.time_spent_ms BIGINT` | AC2 ✅ | idem |
| `god_tasks.archived BOOLEAN DEFAULT false` | AC2 ✅ + AC5 ✅ | default coberto |
| `god_tasks.clickup_status_id VARCHAR(50)` | AC2 ✅ | |
| `god_tasks.clickup_status_label VARCHAR(50)` | AC2 ✅ | **Divergência PRD/SPEC — ver §"Decisão sobre divergência"** |
| `god_tasks.clickup_list_id VARCHAR(50)` | AC2 ✅ + AC3 ✅ | índice coberto |
| `god_tasks.clickup_folder_id VARCHAR(50)` | AC2 ✅ + AC3 ✅ | idem |
| `god_tasks.clickup_parent_id VARCHAR(50)` | AC2 ✅ | sem índice — ok, não é hot path |
| `god_tasks.last_event_id VARCHAR(150)` | AC2 ✅ | sem índice — ok |
| `god_tasks.webhook_version INT DEFAULT 0` | AC2 ✅ + AC5 ✅ | default coberto |
| `idx_god_tasks_clickup_list_id` | AC3 ✅ | |
| `idx_god_tasks_clickup_folder_id` | AC3 ✅ | |
| `idx_god_tasks_archived` (parcial) | AC3 ✅ | re-entrância não testada (Q-6) |
| `god_task_subtasks.clickup_id VARCHAR(50)` | AC2 ⚠️ | **JÁ EXISTE como `text` (Q-1)** — AC passa por idempotência mas em estado divergente |
| `god_task_subtasks.clickup_synced_at TIMESTAMPTZ` | AC2 ✅ | |
| `god_task_subtasks.clickup_status TEXT` | AC2 ✅ | |
| `idx_god_task_subtasks_clickup_id` UNIQUE | AC3 ⚠️ | **Colide com `idx_subtasks_clickup_id` existente (Q-1, Q-6)** |
| `god_task_checklist.clickup_id VARCHAR(50)` | AC2 ✅ | |
| `god_task_checklist.clickup_checklist_group_id VARCHAR(50)` | AC2 ✅ | |
| `god_task_checklist.assignee_id VARCHAR(50)` | AC2 ✅ | semanticamente duplica `assignee TEXT` legacy (sem colisão; design ok) |
| `idx_god_task_checklist_clickup_id` UNIQUE | AC3 ✅ | |
| `god_task_comments.clickup_comment_id VARCHAR(50)` | AC2 ✅ | |
| `god_task_comments.parent_comment_id VARCHAR(50)` | AC2 ✅ | |
| `god_task_comments.resolved BOOLEAN DEFAULT false` | AC2 ✅ + AC5 ✅ | |
| `god_task_comments.reactions JSONB DEFAULT '[]'::JSONB` | AC2 ✅ + AC5 ✅ | teste do default **TEM BUG (Q-3)** |
| `god_task_comments.assignee TEXT` | AC2 ✅ | |
| `god_task_comments.mentions TEXT[]` | AC2 ✅ | |
| `god_task_comments.edited_at TIMESTAMPTZ` | AC2 ✅ | |
| `god_task_comments.raw JSONB` | AC2 ✅ | |
| `idx_god_task_comments_clickup_id` UNIQUE | AC3 ✅ | |
| `idx_god_task_comments_task_id` | AC3 ✅ | |
| `god_task_dependencies.clickup_dep_id VARCHAR(50)` | AC2 ✅ | |
| `god_task_dependencies.dep_type TEXT CHECK (...)` | AC2 ✅ + AC6 ⚠️ | **CHECK testado por INSERT com bug NOT NULL (Q-4)** + design duplicado com `tipo` legacy (Q-2) |
| `god_task_tags.clickup_tag_name VARCHAR(100)` | AC2 ✅ | |
| `god_task_tags.cor VARCHAR(20)` | AC2 ✅ | |

**Resumo**: 30 colunas + 7 índices = **37 itens DDL no SPEC §2.1**. Todos têm AC formal cobrindo, mas **4 itens entram em estado degradado pelos issues Q-1/Q-2/Q-3/Q-4** (AC fica "verde" mas o estado real é divergente do SPEC).

## Testes adicionais sugeridos

1. **Pre-flight check de pre-existência** (rodar ANTES de aplicar):
   ```sql
   SELECT table_name, column_name, data_type
   FROM information_schema.columns
   WHERE table_schema = 'public'
     AND table_name IN ('god_tasks','god_task_subtasks','god_task_checklist',
                        'god_task_comments','god_task_dependencies','god_task_tags')
     AND column_name IN (
       'due_date_ts','start_date_ts','time_estimate_ms','time_spent_ms','archived',
       'clickup_status_id','clickup_status_label','clickup_list_id','clickup_folder_id',
       'clickup_parent_id','last_event_id','webhook_version',
       'clickup_id','clickup_synced_at','clickup_status',
       'clickup_checklist_group_id','assignee_id',
       'clickup_comment_id','parent_comment_id','resolved','reactions','assignee',
       'mentions','edited_at','raw',
       'clickup_dep_id','dep_type',
       'clickup_tag_name','cor'
     );
   ```
   Esperado: 1 linha (apenas `god_task_subtasks.clickup_id`). Se vier mais → ALERTA.

2. **Pre-flight check de índices conflitantes**:
   ```sql
   SELECT indexname, indexdef FROM pg_indexes
   WHERE schemaname='public'
     AND tablename IN ('god_tasks','god_task_subtasks','god_task_checklist',
                       'god_task_comments','god_task_dependencies','god_task_tags');
   ```
   Esperado: registra estado atual. Pós-migration: diff deve mostrar EXATAMENTE +7 índices.

3. **Sanidade do `reltuples`** (cobre Q-7 parcialmente):
   ```sql
   SELECT relname, reltuples::BIGINT AS rows_approx
   FROM pg_class WHERE relname IN
     ('god_tasks','god_task_subtasks','god_task_checklist',
      'god_task_comments','god_task_dependencies','god_task_tags');
   ```
   Esperado: nenhuma > 200k → aplica direto. Alguma > 200k → janela manutenção.

4. **Teste pós-PostgREST reload via API REST** (cobre AC7 com prova externa, não só `NOTIFY`):
   ```bash
   curl -s "https://knusqfbvhsqworzyhvip.supabase.co/rest/v1/god_tasks?select=id,due_date_ts,webhook_version&limit=1" \
     -H "apikey: <anon>" | jq .
   ```
   Esperado: resposta JSON com chaves `due_date_ts` e `webhook_version` (mesmo que valor null). Se vier `PGRST204 column not found` → reload não pegou → restart API manual.

5. **CHECK constraint corrigido** (cobre Q-4):
   ```sql
   -- precisa de 2 tasks dummy primeiro
   WITH t AS (
     INSERT INTO public.god_tasks (titulo, status) VALUES ('qa-dummy-a','pendente'), ('qa-dummy-b','pendente')
     RETURNING id
   ), pair AS (SELECT array_agg(id) AS ids FROM t)
   INSERT INTO public.god_task_dependencies (task_id, depends_on, tipo, dep_type)
   SELECT ids[1], ids[2], 'finish_to_start', 'invalid' FROM pair;
   -- Esperado: ERROR 23514 check_violation na coluna dep_type
   -- Cleanup: DELETE FROM public.god_tasks WHERE titulo LIKE 'qa-dummy-%';
   ```

## Decisão sobre divergência conhecida

**`clickup_status_label` em SPEC §2.1 mas ausente do PRD §5.1 RF-01:**

- **PRD RF-01 lista** (verificado linha 164 do PRD): `due_date_ts, start_date_ts, time_estimate_ms, time_spent_ms, archived, clickup_status_id, clickup_list_id, clickup_parent_id, last_event_id, webhook_version`. **NÃO inclui `clickup_status_label` nem `clickup_folder_id`.**
- **SPEC §2.1 inclui** `clickup_status_label VARCHAR(50)` e `clickup_folder_id VARCHAR(50)`.
- SM decidiu seguir SPEC (12 colunas em vez de 10 do PRD).

**QA confirma a decisão do SM (seguir SPEC como canônico).** Justificativa:

1. **`clickup_status_label`** é semanticamente necessário: `clickup_status_id` é o UUID do status no ClickUp (estável), `clickup_status_label` é o texto mostrado ("Em revisão"). Sem o label, o frontend precisaria fazer JOIN extra com uma tabela de status que não existe ainda no Spalla — ou cachear o label em outro lugar. Custo de adicionar agora: 1 VARCHAR(50). Custo de adicionar depois: nova migration + mudança em apply_task_snapshot.
2. **`clickup_folder_id`** também é necessário: o épico E0.S2 cria `god_folders` e `god_lists.folder_id`, mas `god_tasks.clickup_list_id` sozinho não dá pra fazer rollup "tasks de um folder" sem JOIN. Espelhar o ID denormalizado é prática brownfield padrão (ClickUp faz isso na própria API).
3. **PRD v2 §5.1 está incompleto** — é descritivo, não normativo. SPEC é o source-of-truth para DDL. O Gate PO v2 aprovou com 7 issues não-bloqueantes; esta divergência **não foi sinalizada** como issue, o que reforça que PO aceitou implicitamente SPEC como canônico.

**Recomendação**: SM (ou Orion) adicione 1 linha ao PRD §5.1 RF-01 retroativamente, listando `clickup_status_label` e `clickup_folder_id`, para fechar a divergência documentalmente. Não bloqueia o dev.

## Pronto pra @dev pegar?

**Liberado COM ressalvas — corrigir 4 issues HIGH antes de @dev pegar.**

### Ações requeridas (responsável: SM / River)

- [ ] **Q-1**: Adicionar task explícita "DROP INDEX IF EXISTS idx_subtasks_clickup_id antes do CREATE UNIQUE" + pre-flight check de duplicatas em `god_task_subtasks.clickup_id`.
- [ ] **Q-2**: Documentar em Dev Notes a coexistência intencional de `tipo` (Gantt legacy) e `dep_type` (mirror ClickUp) — OU decidir com Orion se vale renomear `tipo` para `tipo_gantt`. Recomendação: **manter ambos**, dev notes explica.
- [ ] **Q-3**: Corrigir typo `autor` → `author` na linha 116 da story (script de teste do default `reactions`).
- [ ] **Q-4**: Reescrever o INSERT de teste do AC6 com `task_id` e `depends_on` válidos para violar SÓ o CHECK em `dep_type`, não NOT NULL.

### Ações sugeridas (não bloqueantes, mas recomendadas)

- [ ] Q-5: adicionar instrução de PR cross-fork.
- [ ] Q-6: adicionar teste de diff de índices (antes vs depois) para confirmar +7 e não duplicar.
- [ ] Q-7: declarar threshold concreto para janela de manutenção (sugiro 200k linhas).
- [ ] Q-8: estender AC2 para validar tipos.
- [ ] Q-9-11: pequenos polimentos.

### Decisão final

Quando os 4 HIGHs forem endereçados, **a story pode mudar de status Draft → Ready** e `@dev *develop-story E0.S1` pode ser invocado. Os MEDs/LOWs podem ser absorvidos pelo dev durante implementação (são fricções, não bloqueios). O DDL canônico no SPEC §2.1 está correto e validado contra o schema real do repo — o problema é só na story (forma), não no SPEC (substância).

---

**Quinn (Guardian) · aiox-qa · 2026-05-26**
