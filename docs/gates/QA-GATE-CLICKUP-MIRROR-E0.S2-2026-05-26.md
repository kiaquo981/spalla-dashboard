---
gate: QA-GATE-CLICKUP-MIRROR-E0.S2
story: E0.S2 — Migration 2: criar 8 tabelas novas
data: 2026-05-26
revisor: Quinn (aiox-qa)
versao: v1
escopo: pré-dev (story Draft → Ready)
referencia_anterior:
  - docs/gates/QA-GATE-CLICKUP-MIRROR-E0.S1-2026-05-26.md (v1 CONCERNS)
  - docs/gates/QA-GATE-CLICKUP-MIRROR-E0.S1-V2-2026-05-26.md (v2 PASS)
---

# QA Gate — E0.S2 (3ª rodada da sessão)

## QA Gate Decision: **PASS**

---

## Resumo executivo

SM absorveu **as 11 lições da S1 preventivamente** e aplicou todas corretamente. A divergência "10 vs 11 índices" foi resolvida e documentada no AC9 com nota explícita. Issues NOVOS da S2 (CASCADE, BIGSERIAL, composite PKs, ordem CREATE→ALTER, JSONB) estão todos endereçados em Dev Notes ou ACs. Story está executável em 1 dia e pronta para `*develop-story E0.S2`.

---

## Lições da S1 absorvidas (matriz 11 itens)

| Lição S1 | Status S2 | Notas |
|----------|-----------|-------|
| Q-1 FK parents existem | ✅ PASS | PRE-CHECK 2 confirma 4 parents (`god_spaces`, `spalla_members`, `god_tasks`, `god_lists`); risco doc'd que `spalla_members` já tem 6 membros |
| Q-3 Sem typos `autor`→`author` | ✅ PASS | Nomes literais do SPEC §2.2: `role`, `download_status`, `parent_type`, `tipo`, `source`, `status`, `scope` — todos batem |
| Q-4 CHECK via CTE com NOT NULL | ✅ PASS | AC6 cobre 7 CHECKs via CTE quando há FK (`task_id`/`member_id`); INSERTs diretos onde todos campos NOT NULL são fornecidos. Erro esperado `23514` declarado em cada teste |
| Q-5 PR cross-fork literal | ✅ PASS | Task explícita com `gh pr create --repo case-company/spalla-dashboard --base develop` e nota "não via UI" |
| Q-6 Diff de índices | ✅ PASS | PRE-CHECK 4 captura snapshot; pós-migration faz diff esperando "+8 tabelas + nova coluna em god_lists". Idempotência 2× testada |
| Q-7 Threshold de janela | ✅ N/A correto | Dev Notes explicita "tabelas vazias = lock trivial, sem janela formal". Não aplica threshold inapropriado |
| Q-8 Tipos/defaults explícitos | ✅ PASS | AC3 + teste em §Requisitos de teste usa `data_type` + `column_default` + `is_nullable`. Confere `billable=false`, `last_synced_at_ms=0`, `fail_count=0`, `ativo=true`, `visivel_no_spalla=true`, `download_status='pending'`, `role='assignee'`, `id=bigint` (BIGSERIAL) |
| Q-10 Smoke test prod | ✅ PASS | Task explícita: `GET /api/clickup/command-center` pré/pós migration com "mesmo status (regressão zero)" |
| S1-AC7 PostgREST reload | ✅ PASS | AC10 dedicado com `NOTIFY pgrst, 'reload schema'` + validação via `curl` (esperado `[]`, fallback restart manual) |
| Idempotência | ✅ PASS | Task explícita "rodar duas vezes em dev — não deve retornar erro"; `IF NOT EXISTS` em todos os CREATE/ALTER do SPEC |
| Comentário anti I-13b | ✅ PASS | Cabeçalho explícito da migration declara: tabela `god_views` ≠ views `vw_god_*` em `08-SQL-god-views-v2.sql`. Lista as 9 PostgreSQL views por nome |

**Score: 11/11.** Nenhuma lição S1 foi perdida.

---

## Issues NOVOS específicos da S2

| ID | Sev | Categoria | Issue | Sugestão |
|----|-----|-----------|-------|----------|
| S2-N1 | Low | Documentação | `god_task_activity_log.task_id` FK sem `ON DELETE` (default `NO ACTION`) — divergência das outras 3 FKs que têm `ON DELETE CASCADE`. Não está documentado como intencional. | Adicionar 1 linha em Dev Notes: "task_id em activity_log NÃO tem CASCADE para preservar histórico de auditoria de tasks deletadas (event_id continua único, payload preserva clickup_task_id)". Não bloqueia — semântica óbvia. |
| S2-N2 | Low | Documentação | `god_task_assignees` sem coluna `id` (composite PK) está documentado em Dev Notes mas convém ressaltar em AC4 que upsert usa `ON CONFLICT (task_id, member_id, role) DO UPDATE` — informação útil pro E0.S6. | Já está em Dev Notes ("para upsert: ON CONFLICT..."). OK, não bloqueia. |
| S2-N3 | Info | Risco doc | `raw JSONB` em 4 tabelas sem CHECK de tamanho (god_folders, god_task_attachments, god_task_time_entries, god_views) — payloads grandes do ClickUp podem inflar tabelas. | Anotar como I-15 do épico: monitorar `pg_total_relation_size` pós-bootstrap. Não bloqueia esta story. |
| S2-N4 | Info | Risco doc | `god_clickup_webhooks.events TEXT[]` sem CHECK de valores aceitos — array pode vir com evento inválido do ClickUp. | Validação semântica fica no app-layer (event router em S1-feita ALTER). OK não validar no DDL. |

**Nenhum issue Medium/High/Critical.** Os 4 são informacionais ou docs.

---

## Validação dos pontos específicos pedidos

### ALTER em `god_lists` adicionar `folder_id`
- AC8 cobre: query `information_schema.columns` esperando `data_type='character varying'`, `is_nullable='YES'`.
- Risco lock: nullable sem default = O(1) em PG11+. Documentado em Dev Notes.
- Linhas em `god_lists`: ALTER nullable sem default = sem rewrite, sem lock significativo.
- Ordem CREATE→ALTER: linha 185 do SPEC (`CREATE TABLE god_folders` → `ALTER TABLE god_lists ADD COLUMN folder_id REFERENCES god_folders(id)`) já está na ordem correta. Risco S2-doc'd na tabela de riscos: "FK em `god_folders` resolve porque é criada primeiro".

### Composite PKs
- AC4 cobre: query `information_schema.table_constraints` JOIN `key_column_usage` com `ordinal_position`. Conferência explícita: "god_task_assignees tem 3 colunas na PK; god_clickup_sync_state tem 2".

### BIGSERIAL em `god_task_activity_log.id`
- AC4 declara `id BIGSERIAL`.
- AC3 + teste em §Requisitos de teste valida `data_type='bigint'`.
- Risco RLS sobre sequence: sequences herdam permissões via `GRANT USAGE ON SEQUENCE` — o épico E0.S3 (RLS) precisa cobrir isso. **Sinalizado pra próxima story (S3), não bloqueia S2.**

### ON DELETE CASCADE
- `god_task_assignees.task_id` CASCADE: AC presente (PK composta + FK). Comportamento intencional — deletar uma task limpa assignees.
- `god_task_attachments.task_id` CASCADE: idem.
- `god_task_time_entries.task_id` CASCADE: idem.
- AC5 valida que FK violation retorna `23503`. **Não há AC que valide CASCADE comportamental (DELETE task → assignees somem)** — mas o épico raramente deleta tasks em prod (one-way mirror), então cobertura via AC futura é suficiente.

### `god_task_activity_log.task_id` sem ON DELETE
- Confirmado no SPEC linha 269: `task_id UUID REFERENCES public.god_tasks(id)` sem CASCADE.
- Issue S2-N1 (Low) — sugerir 1 linha de Dev Notes. Não bloqueia.

### CHECK em `god_views.tipo` com 15 valores
- Documentado em Dev Notes como I-14: "se ClickUp adicionar `pivot_table`, nova migration ALTER será necessária". Risco aceitável.
- AC6 testa rejeição de tipo inválido (`'unknown'` → `23514`).

### `god_clickup_webhooks.events TEXT[]` sem CHECK
- Aceitável. Validação semântica no app-layer.

### Ordem de execução (CREATE → ALTER)
- SPEC §2.2 linha 173-185: `CREATE TABLE god_folders` (173-184) **antes** de `ALTER TABLE god_lists ADD COLUMN folder_id REFERENCES god_folders(id)` (185).
- Story task "Copiar DDL literal do SPEC §2.2 — não reescrever" preserva ordem. ✅

---

## Divergência 10 vs 11 índices

**Confirmado contra SPEC §2.2 (linhas 184, 198, 218-220, 238-239, 262, 282-285):**

| Tabela | Índices criados |
|--------|-----------------|
| god_folders | 1 (space_id) |
| god_task_assignees | 1 (member_id) |
| god_task_attachments | 2 (task_id, partial pending) |
| god_task_time_entries | 2 (task, member) |
| god_views | 1 (parent_type, parent_id) |
| god_task_activity_log | **4** (task, clickup_task, received DESC, partial outcome='error') |
| god_clickup_webhooks | 0 |
| god_clickup_sync_state | 0 |
| **TOTAL** | **11** |

**SM está correto: são 11 índices, não 10.** O prompt original do PM contava errado. AC9 documenta com nota explícita: *"Esperado: 11 linhas (god_task_activity_log tem 4 índices). Nota: o prompt lista 10 índices mas o DDL cria 11."* Excelente captura preventiva.

---

## Sanity check contra SPEC §2.2

| Item | Esperado | Story bate |
|------|----------|-----------|
| 8 tabelas | ✅ | god_folders, god_task_assignees, god_task_attachments, god_task_time_entries, god_views, god_task_activity_log, god_clickup_webhooks, god_clickup_sync_state |
| 11 índices | ✅ | AC9 lista os 11 com nome literal |
| ALTER em god_lists | ✅ | AC8 dedicado |
| CHECKs literais | ✅ | `role IN ('assignee','watcher')`, `download_status IN (...)`, `parent_type IN ('space','folder','list')`, `tipo IN (15)`, `source IN ('webhook','reconcile','bootstrap','manual')`, `status IN ('active','degraded','failing','retired')`, `scope IN ('global','list','folder','space','bootstrap')` — todos batem |
| UNIQUE em 6 colunas | ✅ | `clickup_folder_id`, `clickup_attachment_id`, `clickup_entry_id`, `clickup_view_id`, `event_id`, `clickup_webhook_id` — AC7 cobre exemplar + lista os outros 5 |
| Defaults | ✅ | `billable=false`, `last_synced_at_ms=0`, `fail_count=0`, `download_status='pending'`, `role='assignee'`, `ativo=true`, `visivel_no_spalla=true` — todos espelham SPEC |
| FK `spalla_members` (não membros) | ✅ | Nome correto em todas as FKs |

**Zero drift detectado.**

---

## Tamanho/executabilidade

- **16 tasks vs S1 (12 tasks):** justificado — 8 CREATEs + 1 ALTER + 11 índices + 7 CHECKs + 6 UNIQUEs vs 1 ALTER da S1.
- **10 ACs vs S1 (10 ACs):** mesma granularidade, cobertura adequada.
- **Estimativa 1 dia (S1 ½-1d):** realista. Cenário low ½ dia, high 1 dia documentados.
- **Paralelismo:** zero overlap de DDL com S1 confirmado (S1=ALTER em `god_tasks`, S2=CREATE TABLEs + ALTER em `god_lists`). Pode rodar em paralelo sem conflito.

---

## Pronto pra @dev?

**Liberado pra `@dev *develop-story E0.S2`.**

Comentários opcionais (não bloqueiam):
1. Considerar adicionar 1 linha em Dev Notes sobre `god_task_activity_log.task_id` sem CASCADE (S2-N1).
2. Quando E0.S3 for escrita, garantir `GRANT USAGE ON SEQUENCE god_task_activity_log_id_seq` (BIGSERIAL precisa de policy explícita para writes via PostgREST anon/service).

---

## Métricas da sessão de gates (3 rodadas)

- S1 v1: CONCERNS (8 issues, 4 críticos)
- S1 v2: PASS (todos corrigidos)
- **S2 v1: PASS direto** (lições absorvidas preventivamente — SM curva de aprendizado correta)

**Aprendizado meta:** preview-gate (lições da story irmã aplicadas antes do gate) reduziu fricção de 2 rodadas pra 1. Padrão reusável pra próximas migrations E0.S3-S8.
