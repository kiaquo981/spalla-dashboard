# QA Gate V2 — E0.S6 · `apply_task_snapshot` core (Story v2)

- **Gate ID:** QA-GATE-CLICKUP-MIRROR-E0.S6-V2-2026-05-26
- **Story:** E0.S6 v2 — `docs/stories/STORY-CLICKUP-MIRROR-E0.S6-apply-task-snapshot.md` (408L, 15 ACs, 14 tasks)
- **Tipo:** Preview-gate (pre-implementação) — Round 2
- **Reviewer:** Quinn (aiox-qa)
- **Data:** 2026-05-27
- **Gate anterior:** QA-GATE-CLICKUP-MIRROR-E0.S6-2026-05-26 (NEEDS_WORK)
- **Decisão:** **CONCERNS** — 4 issues V1 endereçados (PASS), mas issue novo CRITICAL detectado: PR #714 NÃO criou UNIQUE em `god_task_tags.clickup_tag_name`. Story trata isso corretamente via AC8 PRE-CHECK, mas é um bloqueio operacional que precisa virar issue formal antes do @dev arrancar.

---

## 1. Validação dos 4 issues do gate anterior

### I-S6-01 (CRITICAL) — Diff tags M:N catálogo + relations + UNIQUE check
**Endereçado em AC7 + AC8 + Dev Notes.**

- **AC7** (linha 52) descreve o algoritmo de 3 passos: (1) UPSERT em `god_task_tags` por `clickup_tag_name`; (2) UPSERT em `god_task_tag_relations` por `(task_id, tag_id)`; (3) DELETE em relations para tags removidas. Catálogo nunca é deletado (tags órfãs OK na v1). Verificável via `grep -n "god_task_tags\|god_task_tag_relations"` ≥4 matches.
- **AC8** (linha 54) adiciona PRE-CHECK runtime do índice UNIQUE em `god_task_tags.clickup_tag_name` via `pg_indexes`. Se ausente → `RuntimeError` antes de qualquer escrita. Trava operacional, não silenciosa.
- **Dev Notes** linha 211-220 documenta o racional: "Se UNIQUE não existir, o UPSERT de catálogo vai criar duplicatas silenciosamente no prod. O PRE-CHECK em AC8 serve exatamente para tornar isso um erro óbvio em vez de drift silencioso."
- **Veredito:** **PASS** — design correto. Mas ver §3 (issue novo bloqueador).

### I-S6-02 (HIGH) — UPSERT-or-INSERT explícito + outcome 4-state
**Endereçado em AC2 + AC3.**

- **AC2** (linha 42) define enum estrito de 4 valores: `'created' | 'applied' | 'no_op' | 'partial'`. "Nenhum outro valor é permitido." — verificável via tipo de retorno.
- **AC3** (linha 44) prescreve `POST god_tasks?on_conflict=operon_id` com header `Prefer: return=representation, resolution=merge-duplicates`. Verificável via `grep -n "on_conflict=operon_id"` ≥1 match.
- **T3.4** (linha 123-128) detalha detecção de `_is_new` via status 201 vs 200 + check `created_at == updated_at`. Mapeia direto para outcome `'created'` vs `'applied'`.
- **Veredito:** **PASS** — colapsa `taskCreated` e `taskUpdated` num único caller, exatamente como recomendado no gate v1.

### I-S6-03 (HIGH) — Diff assignees por role + member_id missing graceful + race
**Endereçado em AC5 + AC6 + Dev Notes.**

- **AC5** (linha 48) força diff em dois passes independentes: `role='assignee'` (usa `t['assignees']`) e `role='watcher'` (usa `t.get('watchers', [])`). SELECT filtra por `(task_id, role)` em cada passe — "nunca mistura roles num único diff." Verificável via dois greps separados.
- **AC6** (linha 50) cobre member_id ausente em `spalla_members`: SKIP silencioso + log em `god_task_activity_log` com `outcome='partial'` + `warnings` populado. Verificável via teste AC13 cenário 4.
- **Dev Notes** linha 283-294 documenta racional do role-split (PK composite `(task_id, member_id, role)` permitiria mesma pessoa em ambos roles; misturar diff causa perda de dados silenciosa) e racional do skip graceful (E3 reconcile resolve quando membro chegar).
- **Race condition** linha 296-300: documentada como **known limitation v1**, com mitigação futura `SELECT FOR UPDATE` em E3. Decisão explícita conforme gate v1 recomendou.
- **Veredito:** **PASS** — todos os 3 buracos do gate v1 fechados.

### I-S6-04 (HIGH) — `extra_prefer` patch em `supabase_request`
**Endereçado em AC4 + T2.**

- **AC4** (linha 46) define assinatura `extra_prefer=None`, comportamento aditivo, header montado como `return=representation, {extra_prefer}` quando provido. Default-None preserva 100% comportamento atual. Verificável via `grep -n "extra_prefer" app/backend/14-APP-server.py` ≥2 matches.
- **T2** (linhas 90-99) tem 5 sub-tarefas granulares: ler linhas 1362-1439, editar assinatura, patch de headers, contar callers antes/depois (`grep -c` invariante), validar import.
- **Dev Notes** linhas 222-246 mostram o diff exato de 3 linhas + justifica rejeição da Opção A (bypass http.client). Confirmado bate com o helper atual (linha 1360 do `14-APP-server.py` verificado: `'Prefer': 'return=representation'` hardcoded, sem parâmetro custom).
- **Veredito:** **PASS** — Opção B aplicada como recomendado, additivamente, com checagem de invariante de callers.

**Resumo:** 4/4 issues HIGH/CRITICAL endereçados de forma substantiva, não cosmética.

---

## 2. Validação ponto-a-ponto dos requisitos do lead

### 2.1 AC2 outcome enum tem 4 valores?
**PASS.** AC2 linha 42 enumera explicitamente `'created' | 'applied' | 'no_op' | 'partial'` e veda outros valores. T3.3 mapeia: `_is_new=True` → 'created'; senão 'applied'; warnings não-vazias → 'partial'. AC13 cenário 2 cobre 'no_op'. Cobertura completa dos 4 estados.

### 2.2 AC4 verificável via grep — `extra_prefer` aparece no patch?
**PASS.** Critério de verificação literal embutido no AC: `grep -n "extra_prefer" app/backend/14-APP-server.py` ≥2 matches (assinatura + uso interno). T5.2 reforça o grep como gate de qualidade. Implementação esperada bate com o helper real (verificado linha 1360-1373).

### 2.3 AC8 pre-check UNIQUE — confronto com migration `20260527010000_clickup_mirror_extensions.sql`
**CRITICAL FINDING.** Verifiquei a migration de E0.S1 (branch `feature/e0-s1-clickup-extensions`, commit `9173f68`):

```sql
-- 6. god_task_tags — 2 colunas (sem índice adicional)
ALTER TABLE public.god_task_tags
  ADD COLUMN IF NOT EXISTS clickup_tag_name VARCHAR(100),
  ADD COLUMN IF NOT EXISTS cor              VARCHAR(20);
```

**O comentário literal da migration diz "sem índice adicional".** Não há `CREATE UNIQUE INDEX` em `clickup_tag_name`. As outras 4 tabelas (`god_task_subtasks`, `god_task_checklist`, `god_task_comments`, `god_task_dependencies`) recebem UNIQUE em seus `clickup_id` — mas `god_task_tags.clickup_tag_name` foi deliberadamente deixado sem.

**Consequência prática:**
- A story corretamente trata isso: AC8 cria um RuntimeError de runtime que vai **sempre disparar** até E0.S1 ser corrigido.
- T1.4 (linha 88) instrui o @dev a verificar via `grep -n "clickup_tag_name"` em migrations e **ABORTAR** T2 se ausente.
- Dev Notes linha 211-220 reforça: "Se retornar vazio: PARAR e abrir issue no PR #714. Não avançar."
- Riscos (linha 375) lista a issue como "Probabilidade Média, Impacto Alto, AC8 PRE-CHECK aborta".

**A story está coerente — trata como bloqueador operacional formal.** Mas o @dev vai bater nessa parede imediatamente. Recomendação: **abrir issue/PR de fix em PR #714 ANTES de iniciar T3**. Sem isso, T3 não roda. AC8 funciona como guard, mas o desbloqueio é fora do escopo desta story.

**Veredito:** **PASS para o design da story** (AC8 captura o gap corretamente); **CONCERN operacional** (E0.S1 precisa ser amendado — `ALTER TABLE god_task_tags ADD CONSTRAINT god_task_tags_clickup_tag_name_uniq UNIQUE (clickup_tag_name)`).

### 2.4 AC13 5 cenários pytest
**PASS.** Linha 64-69 lista os 5 cenários canônicos:
- C1 `test_apply_creates_task_on_first_call` → outcome='created' + POST registrado
- C2 `test_apply_noop_on_identical_second_call` → outcome='no_op' + zero mutações (só log)
- C3 `test_apply_updates_on_new_assignee` → outcome='applied' + `god_task_assignees` em tables_touched
- C4 `test_apply_partial_on_missing_member` → outcome='partial' + warnings com member_id
- C5 `test_apply_dry_run_zero_writes` → tables_touched=[] + zero POST/PATCH/DELETE em mock

Cobre os 4 outcomes + dry_run. Complementado por AC14 (idempotência 3x), AC15 (perf <500ms), e 5 testes de regressão em T4.2 (linhas 167-181): invalid source, webhook increment, reconcile no-increment, manual no-increment, PRE-CHECK negativo. **Total: 13 testes pytest.**

### 2.5 Issues novos da v2 — riscos arquiteturais

#### a) 15 ACs é muito? Story executável em 1,5d?
**CONCERN moderado.** 15 ACs binários + 14 tasks granulares + ~300-350L de produção + ~250-300L de testes + 80L de fixture = ~700L de output. Para 1,5d (12h efetivas) significa ~58L/h — viável com @dev experiente em pytest e Supabase REST, mas **apertado**. Riscos:
- Auto-hidratação de `field_def` (AC9 ramo 3, GET ClickUp) é a parte mais delicada — adiciona 1 dependência runtime nova.
- Mock de `_supa_fn` precisa registrar chamadas POR path pattern (não trivial). Setup de fixture é trabalhoso.

**Recomendação:** considerar isolar AC9 ramo 3 (GET ClickUp para field_defs sem `type`) em sub-AC opcional ou stretch goal — pode virar follow-up se o tempo apertar. AC9 ramos 1+2 (def existe / payload tem type) cobrem o caminho-quente.

#### b) Patch em `supabase_request` afeta todo o backend — risco breaking change?
**LOW risk, confirmado.** Verifiquei a assinatura atual: `def supabase_request(method, path, body=None, _retries=3, _backoff=1.0)`. Adicionar `extra_prefer=None` no fim é estritamente aditivo. O patch nas linhas internas (linhas 1370-1373 do arquivo real) é trivial — só adiciona condicional após o dict de headers. T2.4 inclui a invariante explícita: `grep -c "supabase_request("` antes e depois deve ser idêntico (zero callers novos). T5 não modifica callers existentes. Veredito: safe.

#### c) Auto-hidratação de `field_def`: payload tem schema da def?
**PARTIALLY assumption-based.** A story (linha 49 AC9, linha 146-147 T3.7) diferencia 3 ramos:
1. Def já existe em `god_task_field_defs` — UPSERT direto.
2. Def não existe + payload tem `type` — INSERT local (auto-hidratação do payload).
3. Def não existe + payload NÃO tem `type` — GET `clickup.list_custom_fields(list_id)` + INSERT.

T1.3 (linha 87) instrui o @dev a "Consultar `https://developer.clickup.com/reference/gettask` ... `custom_fields[]` (com `type` e `type_config` sempre presentes ou só em taskCustomFieldUpdated?)". **A story assume que o schema vem no payload de `taskCustomFieldUpdated` mas pode não vir em `taskUpdated` ou bootstrap GET task** — exatamente a ambiguidade levantada no gate v1 §1.4. O ramo 3 (GET de hidratação) cobre o caso pior, mas custa +1 chamada ClickUp por field órfão.

**Veredito:** **assumption documentada e mitigada** via ramo 3. Risco operacional: se bootstrap encontrar muitos fields sem `type` no payload, o overhead de chamadas GET pode ultrapassar o budget de 90min. Mitigação possível: cachear `list_custom_fields(list_id)` por list_id durante bootstrap (não está na story, sugiro adicionar como nota em T3.7).

#### d) Performance budget AC15 (<500ms por apply) viável com 10-20 queries Supabase?
**PASS conceitual.** AC15 mede em mock onde `_supa_fn` retorna instantaneamente — então 500ms é detector de loop O(N²), não de latência rede. Em mock, cada chamada custa ~µs. 18 chamadas mockadas em <500ms = budget folgado de ~27ms cada incluindo overhead Python. Esse AC NÃO valida latência prod — apenas garante ausência de loop quadrático oculto. Ver Dev Notes linha 320-335: cálculo conservador 8-18 queries × 5k tasks × overhead rede = ~7,5min query puro, cabe em 90min com paginação. Validação real-rede fica para gate de E0.S7 (bootstrap).

**Veredito:** **PASS** — AC15 está bem-escopado (detecta O(N²), não promete latência prod).

---

## 3. Issue novo descoberto no review V2

### I-S6-V2-01 (HIGH) — E0.S1 migration NÃO criou UNIQUE em `god_task_tags.clickup_tag_name`

- **Evidência:** `git show feature/e0-s1-clickup-extensions:supabase/migrations/20260527010000_clickup_mirror_extensions.sql` linhas 138-142 mostram `ADD COLUMN IF NOT EXISTS clickup_tag_name VARCHAR(100)` sem `CREATE UNIQUE INDEX`. Comentário literal: "sem índice adicional".
- **Impacto:** AC8 PRE-CHECK vai **sempre** disparar RuntimeError quando o @dev rodar testes contra schema real. AC8 protege contra duplicatas silenciosas, mas torna E0.S6 inexecutável até E0.S1 ser amendado.
- **Mitigação na story:** T1.4 já instrui o @dev a verificar via grep e ABORTAR T2 se ausente — porta de saída correta.
- **Ação necessária ANTES do @dev arrancar:**
  - Criar migration de complemento (ex: `20260527020000_god_task_tags_unique_clickup_name.sql`) com:
    ```sql
    CREATE UNIQUE INDEX IF NOT EXISTS idx_god_task_tags_clickup_tag_name_uniq
      ON public.god_task_tags (clickup_tag_name)
      WHERE clickup_tag_name IS NOT NULL;
    ```
  - OU amendar PR #714 ANTES do merge se ainda for possível.
- **Decisão sugerida:** abrir issue formal apontando para PR #714 + criar story complementar curta (E0.S1.1) ou anexar a migration em T0 da S6 (alteraria escopo). Recomendo a primeira opção (issue + migration de complemento).

**Severidade:** **HIGH** — bloqueia execução de T3 da S6. **Não bloqueia o gate da story** (design está correto), mas bloqueia o início de implementação. @sm deve flaggar isso para o lead antes de spawnar @dev.

---

## 4. Matriz consolidada de issues V2

| ID | Severidade | Status | Owner |
|----|------------|--------|-------|
| I-S6-01 (v1 CRITICAL) | Endereçado em AC7+AC8+DevNotes | **PASS** | — |
| I-S6-02 (v1 HIGH) | Endereçado em AC2+AC3+T3.4 | **PASS** | — |
| I-S6-03 (v1 HIGH) | Endereçado em AC5+AC6+DevNotes (race documentada) | **PASS** | — |
| I-S6-04 (v1 HIGH) | Endereçado em AC4+T2 (5 sub-tarefas) | **PASS** | — |
| I-S6-V2-01 (novo) | E0.S1 sem UNIQUE em clickup_tag_name | **CONCERN HIGH** | @sm + @devops (amend PR #714 ou migration complementar) |
| 15 ACs em 1,5d | Apertado | **CONCERN LOW** | @dev (priorizar AC9 ramos 1-2; ramo 3 opcional se apertar) |
| Auto-hidratação field_def | Cache `list_custom_fields(list_id)` ausente | **CONCERN LOW** | @dev (adicionar dict de cache em T3.7) |
| Patch supabase_request | Aditivo default-None | **PASS** | — |
| AC15 perf budget | Detecta O(N²), não latência prod | **PASS** (escopo correto) | — |
| AC13 cobertura 5 outcomes | 13 testes pytest no total | **PASS** | — |

---

## 5. Decisão de gate

### **CONCERNS** — story aprovada para implementação **CONDICIONAL** à resolução de I-S6-V2-01.

**Justificativa:**
- Os 4 issues HIGH/CRITICAL do gate v1 foram endereçados de forma substantiva (não cosmética) — verificado AC-por-AC contra os fixes prometidos pelo SM.
- A story v2 está executável, com 15 ACs binários verificáveis via grep+pytest, 14 tasks granulares, Dev Notes ricas (racional documentado), perfil de risco completo.
- O único bloqueador novo é externo à story: PR #714 não criou UNIQUE em `clickup_tag_name`. A story corretamente captura isso via AC8 PRE-CHECK + T1.4 ABORT clause.

**Pré-condição para destrancar @dev:**
1. Criar migration complementar `CREATE UNIQUE INDEX ... ON god_task_tags(clickup_tag_name) WHERE clickup_tag_name IS NOT NULL` (ou amendar PR #714).
2. Confirmar que `T1.4` grep retornará match após o fix.

**Pós-condição esperada para próximo gate (pós-implementação):**
- AC8 PRE-CHECK passou (não dispara RuntimeError em mock com índice registrado).
- 13 testes pytest passam (5 AC13 + AC14 + AC15 + 6 regressão).
- AC15 mede < 500ms em mock.
- Greps T5.1-T5.8 todos com matches esperados.
- Patch `supabase_request` aditivo confirmado (zero callers regridem).

**Não há código novo a revisar** — `app/backend/clickup_apply.py` ainda não existe.

---

## 6. Restrições respeitadas

- Não modifiquei nenhum arquivo de aplicação.
- Não toquei na story (autorização apenas para QA Results section quando aplicável).
- Não fiz commit/PR.
- Output em pt-BR, permission to fail aplicada (declarei explicitamente o achado da migration sem UNIQUE em vez de assumir que existia).
- Verificação real via `git show` na branch `feature/e0-s1-clickup-extensions` — não inferência.
