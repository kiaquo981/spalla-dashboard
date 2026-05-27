---
gate_version: 2
story_id: E0.S1
story_path: docs/stories/STORY-CLICKUP-MIRROR-E0.S1-migration-extensions.md
story_version: v1.1
qa_reviewer: Quinn (aiox-qa)
data: 2026-05-26
round: 2
gate_v1: docs/gates/QA-GATE-CLICKUP-MIRROR-E0.S1-2026-05-26.md
decisao: PASS
---

# QA Gate v2 — E0.S1 (Round 2)

## QA Gate Decision (Round 2): **PASS**

### Resumo executivo

Round 1 levantou 4 HIGH (Q-1..Q-4) + 7 MED/LOW (Q-5..Q-11). O SM endereçou **4/4 HIGH com qualidade técnica** e **6/7 MED com comandos concretos verificáveis**. Q-11 (DDL inline) foi deferido com justificativa válida (drift risk vs SPEC §2.1). Decisão Q-1 (aceitar `text` em vez de `VARCHAR(50)`) está documentada como `[AUTO-DECISION]` com justificativa robusta — aceito como divergência cosmética. **Story está pronta pra @dev.**

Único achado novo é LOW cosmético no DoD (item AC9 ambíguo), não bloqueia execução.

---

### Validação dos 4 HIGH endereçados (Q-1..Q-4)

| ID | v1 status | v1.1 verificado | Decisão SM aceita? | Notas |
|----|-----------|-----------------|--------------------|-----|
| Q-1 | HIGH — conflito `text` × `VARCHAR(50)` + índice não-UNIQUE pré-existente | Linhas 117-121 (pré-check duplicatas), 152-159 (DROP + CREATE UNIQUE), 257-263 (Dev Note Q-1 com `[AUTO-DECISION]`) | **Sim** — Opção A (aceitar `text`) é o brownfield-conservador correto; equivalência operacional Postgres entre `text` e `VARCHAR(50)` documentada. AC2 atualizado refletindo `clickup_id text`. | DROP do `idx_subtasks_clickup_id` antigo + CREATE UNIQUE novo está no DDL inline (não delegado ao SPEC). Pré-check de duplicatas é gate de execução real, não afirmação cosmética. |
| Q-2 | HIGH — `dep_type` vs `tipo` sem contexto | Linhas 265-275 (Dev Note Q-2 completa com semântica de cada coluna) + AC9 novo (linha 91) | **Sim** — coexistência é decisão de design defensável (semânticas ortogonais: Gantt local × ClickUp). Não unificar é correto. | Dev Note explica que `tipo` recebe DEFAULT (`finish_to_start`) quando dependência vem do ClickUp — semanticamente neutro. AC9 cobre o teste positivo. |
| Q-3 | HIGH — typo `autor` em scripts SQL | Linhas 195-201, 428-433: todos os scripts SQL usam `author`. Linha 7 (`autor: River`) é metadado YAML do frontmatter e linha 32 é entrada do changelog — não-código, não conta. Confirmado via `grep -n "autor\|author"`: zero ocorrências de `autor` em código SQL. | **Sim** — typo eliminado dos scripts executáveis. | Verificado contra `sql/migrations/07-SQL-god-tasks-schema.sql:55` (`author TEXT NOT NULL DEFAULT 'Equipe'`). |
| Q-4 | HIGH — AC6 teste anti-padrão (mascarado por NOT NULL) | Linhas 181-194 + 398-423 (CTE com 2 tasks dummy, todos NOT NULL preenchidos, viola SOMENTE CHECK) | **Sim** — `WITH CTE` criando `qa-dummy-a/b` (com `titulo` NOT NULL preenchido) + `tipo='finish_to_start'` + `dep_type='invalid'` → dispara especificamente `23514 check_violation`. AC6 reescrito explicita "não erro `23502`". | Cleanup pós-teste documentado. Adiciona ainda teste positivo (`dep_type='blocking'`) para confirmar o caminho feliz. |

**Conclusão HIGH:** 4/4 OK.

---

### Validação dos 6 MED endereçados (Q-5..Q-10) + Q-11 deferido

| ID | v1.1 verificado | Aceito |
|----|-----------------|--------|
| Q-5 | Linhas 219-226: `gh pr create --repo case-company/spalla-dashboard --base develop` literal com título/body. Nota explícita "não via GitHub UI pra evitar fork errado". | Sim |
| Q-6 | Linhas 124-128 (pré-flight `pg_indexes`) + 172-179 (validação pós com diff esperado +7) + 437-446 (procedimento). Diff narrado por nome. | Sim |
| Q-7 | Linhas 131-135 (`reltuples`) + 205 ("`reltuples > 200000` → janela obrigatória") + 283 (Dev Note). Threshold explícito. | Sim |
| Q-8 | AC2 (linhas 60-66) + query expandida `data_type, character_maximum_length, column_default` em linhas 363-389. Cobre tipos e defaults. | Sim |
| Q-9 | Linhas 343-347: nota completa sobre cascata + observação que `idx_subtasks_clickup_id` original (não-UNIQUE) **não é recriado** automaticamente no rollback, com SQL para restaurar manualmente se quiser estado exato. | Sim |
| Q-10 | Linhas 213-218 + 449-454: `curl` com URL real do Supabase Case + `apikey` header + `jq`, com expected output ("JSON com chaves due_date_ts e webhook_version") e sintoma de falha ("PGRST204 column not found → restart API manual"). | Sim |
| Q-11 (deferido) | Continua "copiar do SPEC §2.1" (linha 150). SM justifica: DDL inline = drift risk se SPEC mudar. | **Concordo com deferimento.** SPEC §2.1 é a fonte canônica do épico inteiro (5 migrations); inlinar DDL na story replica fonte e cria sincronização frágil. Risco real, opção válida. |

**Conclusão MED:** 6/6 OK. Q-11 deferimento aceito.

---

### Issues NOVOS detectados na v1.1

| ID | Severidade | Issue | Sugestão |
|----|------------|-------|----------|
| QN-1 | LOW (cosmético) | DoD linha 479 diz `"AC9 verificado — coexistência dep_type/tipo funcional: INSERT com só dep_type OK, INSERT com só tipo OK"`. O "INSERT com só `tipo`" é tecnicamente impossível pela Dev Note Q-2 (que afirma `tipo` é NOT NULL com DEFAULT — não recebe NULL explícito; recebe o default automaticamente). A frase deveria ser: "INSERT com `dep_type` setado + `tipo` no default OK; INSERT sem `dep_type` (NULL) + `tipo` setado OK". | Reescrever o item do DoD ou apenas confiar no AC9 oficial (linha 91), que já está correto. NÃO bloqueia execução — dev experiente lê AC9 corretamente. |
| QN-2 | LOW | Linha 7 do frontmatter ainda diz `autor: River (aiox-sm)` — Q-3 só pediu correção em scripts SQL, mas pra higiene total o frontmatter poderia ficar `author`. Não-issue de execução. | Ignorar. Frontmatter da story é metadata interna, não muda comportamento. |

**Conclusão issues novos:** apenas 2 LOWs cosméticos, ambos não-bloqueantes.

---

### Dúvida residual AC9 (titulo NOT NULL)

**Aceitar como fricção — NÃO é bug.** A preocupação do SM era hipótese sem checar o próprio AC. Verifiquei o teste em linhas 184-194 e 401-407: a CTE **já inclui** `titulo='qa-dummy-a'` e `titulo='qa-dummy-b'`, satisfazendo `god_tasks.titulo NOT NULL`. O teste de AC9 (`dep_type='blocking'` válido) em linhas 415-422 também inclui `titulo`. **Cobertura completa, sem fricção real.** SM se preocupou desnecessariamente — ou estava pensando em código que não escreveu.

---

### Tamanho da story

316 → 510 linhas. Crescimento absorvido principalmente por:
- ~70 linhas em 4 Dev Notes (Q-1, Q-2, Q-4, Q-7) que são contexto, não trabalho extra.
- ~40 linhas em CTEs de teste corrigidas (Q-4) — substituem 2 INSERTs simples.
- ~30 linhas em queries de validação expandidas (Q-6, Q-8) — runtime ~5 segundos.
- ~20 linhas em comentários SQL + procedimentos `curl`.

Trabalho efetivo do dev **continua sendo**: 1 arquivo de migration (~60 linhas DDL copiadas do SPEC §2.1) + ~6 queries de validação que rodam em segundos. **Estimativa ½–1 dia preservada.** As Dev Notes economizam tempo (dev não precisa investigar Q-1/Q-2 sozinho).

---

### Divergência Q-1 (clickup_id text vs SPEC VARCHAR(50))

**Aceitar com nota de revisão na PR — NÃO exigir atualização do SPEC antes.**

Razões:
1. A Dev Note Q-1 (linhas 257-263) documenta a divergência explicitamente com `[AUTO-DECISION]` e justificativa técnica.
2. Equivalência operacional `text` ≡ `VARCHAR(50)` no Postgres para IDs ClickUp (que nunca passam de ~20 chars) — divergência é cosmética.
3. Alterar SPEC antes bloqueia uma migration crítica por ajuste de documentação. Brownfield-discipline: aceitar pré-existente é correto.
4. A PR vai mencionar a divergência no body (já está orientado no `gh pr create`). @qa na revisão da PR pode escalar atualização do SPEC §2.1 após merge.

**Recomendação acionável pro dev:** no body da PR, adicionar linha: *"Note: clickup_id em god_task_subtasks mantido como text (pré-existente migration 20260323210000). SPEC §2.1 lista VARCHAR(50). Divergência cosmética — atualizar SPEC retroativamente."*

---

### Pronto pra @dev pegar?

**Sim. Liberado pra `@dev *develop-story E0.S1`.**

- 4 HIGH endereçados com correção técnica real (não apenas documental).
- 6 MED endereçados com comandos verificáveis.
- Q-11 deferimento é decisão de engenharia válida.
- 2 LOWs novos são cosméticos e não bloqueiam.
- Story cresceu mas estimativa preservada — contexto extra economiza tempo de execução.

**Recomendação de fluxo:**
1. Dev pega `*develop-story E0.S1`.
2. Roda pré-flight (task 1a/1b/1c/1d) e captura outputs.
3. Aplica migration em dev, valida AC2/AC3/AC4/AC5/AC6/AC8.
4. `NOTIFY pgrst, 'reload schema';` + curl AC7.
5. PR cross-fork com nota da divergência Q-1.
6. @qa revisa PR (round 3 — code review da migration real, não review de story).
7. Aplica em prod com janela se `reltuples > 200k`, sem janela caso contrário.

---

**Gate v2 — PASS. Sem ressalvas bloqueantes.**
