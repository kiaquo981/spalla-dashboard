---
title: "E0.S6 — apply_task_snapshot(t, source) core compartilhada bootstrap+reconcile+webhook"
epic: EPIC-CLICKUP-MIRROR-E0-schema-bootstrap
story_id: E0.S6
status: Draft v2
date: 2026-05-27
priority: Critical
estimate: 1.5d
author: River (aiox-sm)
revision: v2 — incorpora 4 issues HIGH/CRITICAL do QA preview-gate (QA-GATE-CLICKUP-MIRROR-E0.S6-2026-05-26)
---

## Histórico de Revisões

| Versão | Data | Autor | Descrição |
|--------|------|-------|-----------|
| v1 | 2026-05-26 | River (aiox-sm) | Design implícito extraído do SPEC + épico E0 (não escrito em disco) |
| v2 | 2026-05-27 | River (aiox-sm) | QA preview-gate retornou NEEDS_WORK com 4 issues HIGH/CRITICAL (I-S6-01..04). Esta versão endereça todos os 4 e adiciona 5 ACs para fechar os buracos identificados. |

## Status

Draft v2

## Executor Assignment

```
executor: "@dev"
quality_gate: "@qa"
quality_gate_tools: ["pytest", "grep supabase_request extra_prefer", "grep ON CONFLICT operon_id"]
```

## Story

**As a** sistema de sincronização do ClickUp Mirror,
**I want** uma função central `apply_task_snapshot(t, source)` idempotente que aplique qualquer payload de task ClickUp v2 em todas as tabelas filhas (`god_tasks`, assignees, watchers, tags, custom field values),
**so that** os três callers — bootstrap (5k tasks novas), webhook (taskCreated/taskUpdated) e reconcile (convergência) — usem exatamente a mesma lógica de persistência, eliminando drift de estado entre as janelas de execução.

## Acceptance Criteria

1. **AC1 — Módulo criado:** Arquivo `app/backend/clickup_apply.py` existe e é importável sem erros por `python -c "from clickup_apply import apply_task_snapshot"`.

2. **AC2 — Interface pública com 4 outcomes:** `apply_task_snapshot` retorna um `dict` cujo campo `outcome` é exatamente um de: `'created'`, `'applied'`, `'no_op'`, `'partial'`. Nenhum outro valor é permitido.

3. **AC3 — UPSERT-or-INSERT via on_conflict + extra_prefer:** A chamada de persistência em `god_tasks` usa `POST god_tasks?on_conflict=operon_id` com header `Prefer: return=representation, resolution=merge-duplicates`. Verificável via grep: `grep -n "on_conflict=operon_id" app/backend/clickup_apply.py` retorna ao menos 1 linha.

4. **AC4 — Patch em supabase_request aceita extra_prefer=None:** `app/backend/14-APP-server.py` na função `supabase_request` aceita parâmetro `extra_prefer=None`. Quando `extra_prefer` é fornecido, o header `Prefer` enviado é `return=representation, {extra_prefer}`. Quando `extra_prefer` é None, comportamento atual é preservado (zero regressão). Verificável via: `grep -n "extra_prefer" app/backend/14-APP-server.py` retorna ao menos 2 linhas (assinatura + uso interno).

5. **AC5 — Diff de assignees por role separado:** O diff de assignees é feito em dois passes independentes: um para `role='assignee'` (usando `t['assignees']`) e outro para `role='watcher'` (usando `t.get('watchers', [])`). Um SELECT filtra por `(task_id, role)` em cada passe — nunca mistura roles num único diff. Verificável via grep: `grep -n "role='assignee'" app/backend/clickup_apply.py` e `grep -n "role='watcher'" app/backend/clickup_apply.py` retornam cada um ao menos 1 linha.

6. **AC6 — member_id ausente em spalla_members: skip + log, outcome='partial':** Se o `member_id` de um assignee/watcher não existe em `spalla_members`, o INSERT na tabela `god_task_assignees` é pulado silenciosamente (sem levantar exceção). O evento é registrado em `god_task_activity_log` com `outcome='partial'` e `metadata` contendo a lista de `member_id`s pulados. O dict de retorno tem `outcome='partial'` e `warnings` populado. Verificável via teste AC13 cenário 4.

7. **AC7 — Diff de tags: catálogo + relations idempotente:** Para cada tag em `t.get('tags', [])`, o algoritmo: (1) faz UPSERT em `god_task_tags` por `clickup_tag_name` (cria no catálogo se novo, ignora se existente); (2) faz UPSERT em `god_task_tag_relations` por `(task_id, tag_id)` para tags novas; (3) DELETE em `god_task_tag_relations` para tags que saíram do payload. O catálogo `god_task_tags` nunca é deletado (tags órfãs são aceitáveis na v1). Verificável via grep: `grep -n "god_task_tags\|god_task_tag_relations" app/backend/clickup_apply.py` retorna ao menos 4 linhas.

8. **AC8 — PRE-CHECK: god_task_tags.clickup_tag_name tem UNIQUE constraint:** Durante o `setup` da função (antes de qualquer escrita), verificar via `SELECT indexname FROM pg_indexes WHERE tablename='god_task_tags' AND indexdef ILIKE '%clickup_tag_name%'` (ou equivalente via `_supa_fn`) que existe índice UNIQUE em `clickup_tag_name`. Se o índice não for encontrado, a função levanta `RuntimeError("god_task_tags.clickup_tag_name lacks UNIQUE constraint — run migration fix before using apply_task_snapshot")` sem escrever nada. **ATENÇÃO:** Se PR #714 (E0.S1) não incluir `CREATE UNIQUE INDEX ON god_task_tags(clickup_tag_name)`, este AC serve como trava que impede uso antes do fix. Verificável via teste unitário AC13 cenário 1 (mock deve incluir o índice) e via teste negativo separado (mock sem índice → RuntimeError).

9. **AC9 — Custom field VALUES: UPSERT por (task_id, field_def_id) + auto-hidratação de DEF:** Para cada item em `t.get('custom_fields', [])`: (1) verificar se `field_def_id` existe em `god_task_field_defs`; (2) se não existir E o payload tem `type` do field, fazer INSERT em `god_task_field_defs` (auto-hidratação); (3) se não existir E o payload NÃO tem `type`, chamar `_clickup_fn.list_custom_fields(list_id)` pra hidratar a def via API (+1 GET, custo raro); (4) UPSERT em `god_task_field_values` por `(task_id, field_def_id)`. Verificável via grep: `grep -n "god_task_field_defs\|god_task_field_values" app/backend/clickup_apply.py` retorna ao menos 4 linhas.

10. **AC10 — webhook_version incrementa SÓ para source='webhook':** Chamadas com `source='reconcile'` ou `source='bootstrap'` NÃO alteram `god_tasks.webhook_version`. Apenas `source='webhook'` (e `source='manual'`, ver AC11) emitem `UPDATE god_tasks SET webhook_version = webhook_version + 1`. Verificável via pytest: `test_bootstrap_source_no_increment_webhook_version` confirma que após `apply_task_snapshot(t, source='bootstrap')` o campo `webhook_version` permanece inalterado no mock.

11. **AC11 — source='manual' aceito sem incrementar webhook_version:** `source='manual'` é aceito (não levanta `ValueError`) e percorre o mesmo caminho de `source='webhook'` EXCETO que NÃO incrementa `webhook_version`. Comentário explícito no código documenta: `# source='manual' is reserved for /api/admin/clickup/replay/{event_id} (SPEC §15). Does not increment webhook_version.`

12. **AC12 — source inválido levanta ValueError antes de qualquer escrita:** `apply_task_snapshot(t, source='foo')` levanta `ValueError("source must be one of: webhook, reconcile, bootstrap, manual")` ANTES de qualquer chamada a `_supa_fn` ou `_clickup_fn`. Verificável via pytest: mock de `_supa_fn` confirma zero chamadas após ValueError.

13. **AC13 — pytest: 5 cenários obrigatórios em tests/test_clickup_apply.py:**
    - **Cenário 1** (`test_apply_creates_task_on_first_call`): mock `_supa_fn` simula god_tasks vazio (GET retorna `[]`). `apply_task_snapshot(fixture_task, source='webhook')` retorna `outcome='created'`. Mock registra ao menos 1 POST para `god_tasks`.
    - **Cenário 2** (`test_apply_noop_on_identical_second_call`): mock simula god_tasks já populado com mesmo payload. Segunda chamada retorna `outcome='no_op'`. Nenhum POST/PATCH/DELETE além de `god_task_activity_log`.
    - **Cenário 3** (`test_apply_updates_on_new_assignee`): mock simula task existente com 1 assignee. Payload tem 2 assignees. Retorna `outcome='applied'` e `tables_touched` contém `'god_task_assignees'`.
    - **Cenário 4** (`test_apply_partial_on_missing_member`): mock simula que `spalla_members` não contém um dos member_ids do payload. Retorna `outcome='partial'` e `warnings` é lista não-vazia com o member_id ausente.
    - **Cenário 5** (`test_apply_dry_run_zero_writes`): `apply_task_snapshot(fixture_task, source='bootstrap', dry_run=True)`. Mock de `_supa_fn` registra zero chamadas de escrita (POST/PATCH/DELETE). `tables_touched` retornado é `[]`.

14. **AC14 — Idempotência 3x verificável em pytest:** Cenário adicional `test_apply_idempotent_three_calls`: três chamadas consecutivas com mesmo `t` e `source='webhook'` resultam em contagens idênticas de assignees/tags/field_values no mock após a 3ª execução. Nenhuma linha duplicada em `god_task_tag_relations` ou `god_task_assignees` (mock rastreia INSERTs e detecta duplicatas via PK).

15. **AC15 — Performance: 1 apply completo < 500ms em mock:** `test_apply_performance_under_500ms`: fixture com 3 assignees + 2 watchers + 4 tags + 2 custom fields. `_supa_fn` mockado retorna instantaneamente. `apply_task_snapshot` completa em < 500ms medido com `time.monotonic()`. Esta asserção valida que nenhum loop tem O(N²) latência oculta que explodiria com 5k tasks no bootstrap.

## CodeRabbit Integration

> **CodeRabbit Integration**: Disabled
>
> CodeRabbit CLI não está habilitado neste repositório.
> Validação de qualidade via processo de review manual + QA gate.

## Tasks / Subtasks

- [ ] T1 — Git setup e contexto
  - [ ] T1.1 — `git fetch upstream && git checkout -b feature/e0-s6-apply-snapshot` a partir de `feature/e0-s5-clickup-client` (E0.S5, PR #719 mergeada) + confirmar que `app/backend/clickup_client.py` existe no branch
  - [ ] T1.2 — Ler `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md` §3 (handlers) + §4.2 (bootstrap apply) completo
  - [ ] T1.3 — Consultar `https://developer.clickup.com/reference/gettask` (ClickUp Task v2) para confirmar campos: `assignees[]`, `watchers[]`, `tags[]` (lista de strings ou objetos?), `custom_fields[]` (com `type` e `type_config` sempre presentes ou só em taskCustomFieldUpdated?)
  - [ ] T1.4 — Verificar branch atual: `grep -n "clickup_tag_name" app/backend/../supabase/migrations/*.sql` — confirmar se `CREATE UNIQUE INDEX ON god_task_tags(clickup_tag_name)` existe. **Se não existir, ABORTAR T2 e reportar ao lead** — PR #714 (E0.S1) precisa ser corrigido antes de prosseguir (AC8 é pré-requisito bloqueante)

- [ ] T2 — Patch em supabase_request (AC4) — **fazer ANTES de criar clickup_apply.py**
  - [ ] T2.1 — Ler `app/backend/14-APP-server.py` linhas 1362-1439 para entender o helper atual
  - [ ] T2.2 — Adicionar `extra_prefer=None` como parâmetro na assinatura: `def supabase_request(method, path, body=None, _retries=3, _backoff=1.0, extra_prefer=None):`
  - [ ] T2.3 — Logo após `'Prefer': 'return=representation'` na montagem do `headers` dict, adicionar:
    ```python
    if extra_prefer:
        headers['Prefer'] = f"return=representation, {extra_prefer}"
    ```
  - [ ] T2.4 — Verificar que nenhum caller existente quebra: `grep -n "supabase_request(" app/backend/14-APP-server.py | wc -l` antes e depois — contagem idêntica, zero mudança de comportamento (parâmetro é default-None)
  - [ ] T2.5 — Rodar suite existente de smoke se disponível, ou ao menos confirmar `python -c "from importlib.util import spec_from_file_location; ..."` que o módulo ainda importa sem erro de sintaxe

- [ ] T3 — Criar `app/backend/clickup_apply.py` (~300-350L) (AC1–AC3, AC5–AC12)
  - [ ] T3.1 — Imports: apenas stdlib (`time`, `logging`, `typing`, `datetime`) + import local do helper: `from __future__ import annotations` (evita forward refs)
  - [ ] T3.2 — Constante enum e validação de source:
    ```python
    _VALID_SOURCES = frozenset({'webhook', 'reconcile', 'bootstrap', 'manual'})
    _WEBHOOK_VERSION_SOURCES = frozenset({'webhook'})  # manual NOT included per AC11
    ```
  - [ ] T3.3 — Função pública `apply_task_snapshot(t, source='webhook', dry_run=False, _supa_fn=None, _clickup_fn=None) -> dict`:
    - Validar source; levantar ValueError se inválido (AC12)
    - Se `_supa_fn` is None: importar `supabase_request` de `14-APP-server` (ou injetar em runtime)
    - PRE-CHECK UNIQUE em god_task_tags.clickup_tag_name (AC8) — executar na 1ª chamada e cachear resultado em `_UNIQUE_CHECK_DONE` flag de módulo
    - Chamar `_upsert_god_task(t, source, supa_fn, dry_run)` → `task_row`
    - Se `task_row['_is_new']` → outcome base = 'created', senão 'applied'
    - Chamar `_diff_assignees(task_id, t.get('assignees', []), 'assignee', supa_fn, dry_run)` → `res_a`
    - Chamar `_diff_assignees(task_id, t.get('watchers', []), 'watcher', supa_fn, dry_run)` → `res_w`
    - Chamar `_diff_tags(task_id, t.get('tags', []), supa_fn, dry_run)` → `res_t`
    - Chamar `_upsert_custom_field_values(task_id, t.get('custom_fields', []), t.get('list', {}).get('id'), supa_fn, clickup_fn, dry_run)` → `res_cf`
    - Consolidar `warnings` de todos os resultados
    - Se source em `_WEBHOOK_VERSION_SOURCES`: PATCH `god_tasks` incrementando webhook_version (AC10)
    - UPDATE `god_tasks.clickup_synced_at` (exceto dry_run)
    - Registrar em `god_task_activity_log` com outcome final
    - Retornar dict com todos os campos da docstring
  - [ ] T3.4 — Função `_upsert_god_task(t, source, supa_fn, dry_run) -> dict`:
    - Extrai `operon_id = t['id']`, `list_id = t.get('list', {}).get('id')`, `folder_id`, `space_id` do payload
    - Se dry_run: retornar `{'_is_new': True}` (assume new para dry_run contar corretamente)
    - POST `god_tasks?on_conflict=operon_id` com `extra_prefer='resolution=merge-duplicates'` (AC3, AC4)
    - Detectar se row foi criada (status 201) ou atualizada (200 + check de `created_at == updated_at`) → flag `_is_new`
    - Retornar `{'id': internal_id, '_is_new': bool, ...campos relevantes}`
  - [ ] T3.5 — Função `_diff_assignees(task_id, clickup_members, role, supa_fn, dry_run) -> dict`:
    - SELECT `god_task_assignees WHERE task_id=? AND role=?` → set atual de member_ids
    - Para cada member em `clickup_members`: verificar existência em `spalla_members`; se não existe → SKIP + adicionar a `skipped_missing_member` list
    - Calcular `to_add = new_set - current_set` e `to_remove = current_set - new_set`
    - Se não dry_run: INSERT novas rows; DELETE rows removidas (AC5)
    - Se `skipped_missing_member` não vazio: registrar warning + outcome='partial' (AC6)
    - Retornar `{'added': N, 'removed': M, 'skipped_missing_member': K, 'warnings': [...]}`
  - [ ] T3.6 — Função `_diff_tags(task_id, clickup_tags, supa_fn, dry_run) -> dict`:
    - Normalizar `clickup_tags` para lista de strings (ClickUp pode mandar `[{'name': 'foo'}]` ou `['foo']` — verificar com fixture)
    - Para cada tag: UPSERT em `god_task_tags(clickup_tag_name, name)` via `POST god_task_tags?on_conflict=clickup_tag_name` — obtém `tag_id`
    - SELECT `god_task_tag_relations WHERE task_id=?` → set atual de tag_ids
    - Calcular set ops; se não dry_run: INSERT novas relations; DELETE relations removidas (AC7)
    - Retornar `{'added': N, 'removed': M}`
  - [ ] T3.7 — Função `_upsert_custom_field_values(task_id, fields, list_id, supa_fn, clickup_fn, dry_run) -> dict`:
    - Para cada field em `fields`:
      1. SELECT `god_task_field_defs WHERE field_id=?` — se existe, pegar `def_id`
      2. Se não existe + payload tem `type`: INSERT em `god_task_field_defs` (auto-hidratação local)
      3. Se não existe + payload NÃO tem `type`: chamar `clickup_fn.list_custom_fields(list_id)` → hidratar def via API (+1 GET) → INSERT
      4. UPSERT em `god_task_field_values(task_id, field_def_id, value_json)` por `(task_id, field_def_id)` (AC9)
    - Retornar `{'upserted': N, 'defs_created': M}`
  - [ ] T3.8 — Função `_resolve_mentorado_id(t) -> None`:
    ```python
    def _resolve_mentorado_id(t) -> None:
        # v1 stub — mapping task→mentorado via folder/list implemented in E1/E2
        # god_tasks.mentorado_id will be NULL until Epic E1 populates this
        return None
    ```
  - [ ] T3.9 — Garantir que nenhum `import requests` ou biblioteca externa além de stdlib existe no arquivo. Verificar via: `grep -n "^import\|^from" app/backend/clickup_apply.py`

- [ ] T4 — Criar fixture e testes (AC13, AC14, AC15)
  - [ ] T4.1 — Criar `tests/fixtures/clickup_task_sample.json` com payload realista ClickUp Task v2 contendo:
    - `id`, `name`, `status`, `list.id`, `folder.id`, `space.id`
    - `assignees`: lista de 3 objetos `{id, username, email}`
    - `watchers`: lista de 2 objetos
    - `tags`: lista de 4 objetos `{name}` (confirmar formato real da API)
    - `custom_fields`: lista de 2 fields, um com `type` presente e outro sem `type` (para testar AC9 ambos os ramos)
    - `date_created`, `date_updated`, `creator`
  - [ ] T4.2 — Criar `tests/test_clickup_apply.py` (~250-300L):
    - Setup: `MockSupaFn` — classe que registra todas as chamadas em `self.calls: list[dict]` e retorna respostas configuráveis por path pattern
    - Setup: `MockClickupFn` — objeto com método `list_custom_fields(list_id)` retornando defs pré-definidas
    - Fixture `fixture_task` carregando `tests/fixtures/clickup_task_sample.json`
    - **test_apply_creates_task_on_first_call** (AC13.1)
    - **test_apply_noop_on_identical_second_call** (AC13.2)
    - **test_apply_updates_on_new_assignee** (AC13.3)
    - **test_apply_partial_on_missing_member** (AC13.4) — mock retorna 404 em `spalla_members?id=eq.<missing>`
    - **test_apply_dry_run_zero_writes** (AC13.5) — `dry_run=True`, assert zero POST/PATCH/DELETE em MockSupaFn
    - **test_apply_idempotent_three_calls** (AC14) — 3 chamadas, conta INSERTs em god_task_assignees e god_task_tag_relations via MockSupaFn, confirma não há duplicatas
    - **test_apply_performance_under_500ms** (AC15) — `time.monotonic()` antes/depois, assert < 0.5s
    - **test_apply_invalid_source_raises_valueerror** (AC12) — assert zero calls em mock
    - **test_apply_webhook_increments_version** (AC10) — source='webhook', verificar PATCH em god_tasks com webhook_version
    - **test_apply_reconcile_no_version_increment** (AC10) — source='reconcile', verificar ausência de PATCH webhook_version
    - **test_apply_manual_source_no_version_increment** (AC11) — source='manual', ausência de webhook_version increment
    - **test_pre_check_raises_when_unique_missing** (AC8) — mock sem índice UNIQUE → RuntimeError
  - [ ] T4.3 — Rodar: `cd app/backend && python -m pytest tests/test_clickup_apply.py -v` — todos passando (5 cenários AC13 + AC14 + AC15 + adicionais)

- [ ] T5 — Verificações de qualidade
  - [ ] T5.1 — `grep -n "on_conflict=operon_id" app/backend/clickup_apply.py` — ao menos 1 match (AC3)
  - [ ] T5.2 — `grep -n "extra_prefer" app/backend/14-APP-server.py` — ao menos 2 matches (AC4)
  - [ ] T5.3 — `grep -n "role='assignee'" app/backend/clickup_apply.py` — ao menos 1 match (AC5)
  - [ ] T5.4 — `grep -n "role='watcher'" app/backend/clickup_apply.py` — ao menos 1 match (AC5)
  - [ ] T5.5 — `grep -n "god_task_tags\|god_task_tag_relations" app/backend/clickup_apply.py` — ao menos 4 matches (AC7)
  - [ ] T5.6 — `grep -n "god_task_field_defs\|god_task_field_values" app/backend/clickup_apply.py` — ao menos 4 matches (AC9)
  - [ ] T5.7 — Confirmar ausência de `import requests`, `import httpx`, `import aiohttp` em `clickup_apply.py` (stdlib-only)
  - [ ] T5.8 — Confirmar ausência de secrets hardcoded: `grep -n "CLICKUP_API_TOKEN\|service_role\|anon_key" app/backend/clickup_apply.py` retorna zero

- [ ] T6 — Commit, push e PR
  - [ ] T6.1 — `git add app/backend/clickup_apply.py app/backend/14-APP-server.py tests/test_clickup_apply.py tests/fixtures/clickup_task_sample.json`
  - [ ] T6.2 — `git commit -m "feat(clickup-mirror): E0.S6 apply_task_snapshot core + extra_prefer helper"`
  - [ ] T6.3 — `git push -u upstream feature/e0-s6-apply-snapshot`
  - [ ] T6.4 — `gh pr create --repo case-company/spalla-dashboard --base develop --head kiaquo981:feature/e0-s6-apply-snapshot --title "feat(clickup-mirror): E0.S6 apply_task_snapshot — UPSERT core + tag diff + assignee role-split + extra_prefer helper"`

## Dev Notes

### ESTA É A FUNÇÃO MAIS CRÍTICA DA INICIATIVA

`apply_task_snapshot` é chamada por 3 callers distintos com volumes radicalmente diferentes:
- **bootstrap**: 5.000+ tasks novas num ciclo de ~90min (domingo 03:00)
- **webhook**: 1 task por evento, latência esperada < 2s
- **reconcile**: lote de tasks que driftearam nos últimos 15min, ~dezenas por ciclo

Bug aqui = drift invisível entre os 3 callers. QA pós-implementação deve cobrir os 3 source values.

### AC8 é pré-requisito de tudo: verificar UNIQUE antes de começar T3

Se `CREATE UNIQUE INDEX ON god_task_tags(clickup_tag_name)` não existir no schema atual (PR #714 / E0.S1), o UPSERT de catálogo de tags vai criar duplicatas silenciosamente no prod. O PRE-CHECK em AC8 serve exatamente para tornar isso um erro óbvio em vez de drift silencioso.

Comando de verificação antes de começar T3:
```bash
grep -r "UNIQUE.*clickup_tag_name\|clickup_tag_name.*UNIQUE" \
  /Users/kaiquerodrigues/code/spalla-dashboard/supabase/migrations/ 2>/dev/null
```
Se retornar vazio: PARAR e abrir issue no PR #714. Não avançar.

### Patch em supabase_request é mínimo e seguro (T2)

O helper atual (linha 1362 de `14-APP-server.py`):
```python
def supabase_request(method, path, body=None, _retries=3, _backoff=1.0):
    ...
    headers = {
        ...
        'Prefer': 'return=representation',
    }
```

Patch necessário (2 linhas, additive):
```python
def supabase_request(method, path, body=None, _retries=3, _backoff=1.0, extra_prefer=None):
    ...
    prefer = 'return=representation'
    if extra_prefer:
        prefer = f"{prefer}, {extra_prefer}"
    headers['Prefer'] = prefer
```

Todos os callers existentes usam o helper sem `extra_prefer` → comportamento 100% preservado. Risco de regressão: mínimo (parâmetro default-None).

**Alternativa rejeitada:** bypass via `http.client` raw direto (já existe em 2 lugares no codebase: `cron_calendar_sync_log` e `wa_groups`). Isso duplicaria código e tornaria rastreabilidade de chamadas Supabase mais difícil. A opção B (estender o helper) é consistente com o padrão da codebase.

### Assinatura final pós-QA

```python
def apply_task_snapshot(
    t: dict,
    source: str = 'webhook',
    dry_run: bool = False,
    _supa_fn=None,    # injetável para testes; default = supabase_request
    _clickup_fn=None  # injetável para testes; default = get_client()
) -> dict:
    """
    Aplica snapshot ClickUp em god_tasks + filhos. Idempotente.

    UPSERT-or-INSERT: cria task se operon_id não existir (bootstrap + taskCreated).
    Diff de assignees POR ROLE: 'assignee' e 'watcher' em passes separados.
    Diff de tags: catálogo god_task_tags (UPSERT por clickup_tag_name) + relations.
    Custom field VALUES: UPSERT por (task_id, field_def_id). Auto-hidrata DEF se faltar.

    Returns:
        {
          'outcome': 'created' | 'applied' | 'no_op' | 'partial',
          'tables_touched': [...],
          'tags_diff': {'added': N, 'removed': M},
          'assignees_diff': {'added': N, 'removed': M, 'skipped_missing_member': K},
          'duration_ms': N,
          'warnings': [...]
        }
    """
```

### Formato real de tags no payload ClickUp

A API ClickUp v2 retorna `tags` como lista de objetos `{name: str, tag_fg: str, tag_bg: str, creator: int}`. A string que chaveamos é `tag['name']`. Confirmação via fixture.

### Diff de assignees por role: por que importa

Schema de `god_task_assignees`: `PRIMARY KEY (task_id, member_id, role)`. Uma mesma pessoa pode ser `assignee` E `watcher` da mesma task — PK composite permite ambos. Se o diff misturar roles, um `DELETE WHERE task_id=X AND member_id=Y` deletaria tanto a row de assignee quanto de watcher, causando perda de dados silenciosa.

### member_id missing: graceful, nunca falha o apply inteiro

Cenário real: membro adicionado no ClickUp segundos antes do webhook chegar. O evento de criação de membro (`memberAdded`) pode ainda não ter sido processado. O comportamento correto na v1 é:
1. SKIP o INSERT com o member_id ausente
2. Logar em `god_task_activity_log` com `outcome='partial'` e `metadata.skipped_members=[...]`
3. Retornar `outcome='partial'` no dict — não 'error'
4. E3 (reconcile) vai resolver o drift quando o membro for criado

Auto-criação de stub de membro (member sem contexto) fica para E1/E2.

### Race condition entre webhooks (known limitation na v1)

Se dois webhooks da mesma task chegarem com 100ms de diferença, dois `apply_task_snapshot` podem executar concorrentemente. A v1 aceita essa janela — o reconcile de E3 (ciclo de 15min) corrige qualquer divergência. Nota no Runbook pós-deployment.

Mitigação futura (E3): `SELECT FOR UPDATE` em `god_tasks WHERE operon_id=?` no início do apply transforma cada apply numa seção crítica por task.

### webhook_version: racional para NÃO incrementar em reconcile/bootstrap

`webhook_version` serve como contador de versão otimista para o caminho webhook — futuramente será usado para CAS (Compare-And-Swap) ao processar eventos em ordem. Reconcile é convergente por definição (sempre produz estado correto independente de ordem), então incrementar seria ruído. Bootstrap roda em janela exclusiva e convergir via ON CONFLICT.

Se reconcile incrementasse, o contador "inflaria" durante a janela de bootstrap (domingo 03:00) e perderia o sinal de "quantos webhooks reais processamos".

### _resolve_mentorado_id: stub explícito na v1

```python
def _resolve_mentorado_id(t) -> None:
    # v1 stub — linkar task→mentorado via folder/list mapping implementado em E1/E2
    # god_tasks.mentorado_id será NULL até E1 popular este campo
    # Ver: Epic E1 (feature/e1-webhook) e Epic E2 (feature/e2-mentorado-mapping)
    return None
```

`god_tasks.mentorado_id` é NULLABLE — views e queries usam LEFT JOIN / COALESCE. Não bloqueia v1.

### Performance: budget por apply

Cálculo conservador para 1 apply típico (sem custom fields novos):
| Operação | Queries |
|----------|---------|
| UPSERT god_tasks | 1 POST |
| SELECT assignees atuais (2 roles) | 2 GET |
| INSERT/DELETE assignees | 0-4 POST/DELETE |
| SELECT tag_relations atuais | 1 GET |
| UPSERT tag catálogo | 0-4 POST (novas tags) |
| INSERT/DELETE tag_relations | 0-4 |
| SELECT field_values atuais | 1 GET |
| UPSERT field_values | 0-2 POST |
| **Total** | **8-18 queries** |

5.000 tasks × 18 queries = 90.000 queries. Em 200 req/s (PostgREST conservador) = ~450s = ~7,5min de query puro. Com paginação e overhead de threads: cabe em 90min (RNF-3). O AC15 (< 500ms por apply em mock) garante que não há O(N²) oculto.

### Injeção de dependência: por que _supa_fn e _clickup_fn

Testes não devem tocar Supabase live (flaky, lento, requer credenciais). A injeção permite:
```python
# Em test
mock_supa = MockSupaFn()
result = apply_task_snapshot(t, _supa_fn=mock_supa, _clickup_fn=mock_clickup)
assert mock_supa.write_calls == 0  # dry_run test

# Em produção (default)
apply_task_snapshot(t)  # usa supabase_request e get_client() automaticamente
```

### Estrutura de arquivos a criar/modificar

| Arquivo | Operação | Linhas estimadas |
|---------|----------|-----------------|
| `app/backend/clickup_apply.py` | CREATE | ~300-350L |
| `app/backend/14-APP-server.py` | MODIFY (3 linhas na def supabase_request) | +3L |
| `tests/test_clickup_apply.py` | CREATE | ~250-300L |
| `tests/fixtures/clickup_task_sample.json` | CREATE | ~80L |

## Testing

- **Framework:** pytest
- **Localização dos testes:** `app/backend/tests/test_clickup_apply.py` (seguir convenção de E0.S5 e E0.S7)
- **Fixture JSON:** `app/backend/tests/fixtures/clickup_task_sample.json`
- **Rodar:** `cd app/backend && python -m pytest tests/test_clickup_apply.py -v`
- **5 cenários obrigatórios** definidos em AC13 (criação, no_op, update, partial, dry_run)
- **2 cenários complementares:** idempotência 3x (AC14) + performance (AC15)
- **4 cenários de regressão:** source inválido (AC12), webhook incrementa version (AC10), reconcile/bootstrap não incrementa (AC10), manual não incrementa (AC11)
- **1 cenário negativo de PRE-CHECK:** UNIQUE ausente → RuntimeError (AC8)
- **Zero calls a Supabase live** em qualquer teste (mock obrigatório)

## Riscos

| Risco | Probabilidade | Impacto | Mitigação |
|-------|--------------|---------|-----------|
| god_task_tags.clickup_tag_name sem UNIQUE (PR #714) | Média | Alto | AC8 PRE-CHECK aborta com RuntimeError antes de qualquer escrita |
| Patch em supabase_request causa regressão | Baixa | Alto | Parâmetro additive default-None; zero impacto em callers existentes |
| ClickUp tags payload com formato inesperado | Baixa | Médio | Fixture cobre `{name: str}` e string pura; runtime fallback com warning |
| Custom field DEF sem `type` no payload bootstrap | Média | Médio | Ramo de fallback via `_clickup_fn.list_custom_fields()` + teste AC9 |
| Race entre 2 webhooks da mesma task | Baixa | Baixo | v1 aceita janela; reconcile E3 corrige em 15min; documentado no Runbook |
| Performance > 500ms por apply (O(N²) oculto) | Baixa | Alto | AC15 detecta via pytest com asserção de tempo |

## Rollback

```bash
git revert <commit-hash>
# Remove os 3 arquivos novos e reverte o patch de 3 linhas no helper
```

Patch em `supabase_request` é additive (default-None) — reverter é trivial. Nenhuma migration de schema nesta story.

## Dependências

### Bloqueia esta story (upstream)
- **E0.S1 (PR #714):** `god_task_tags.clickup_tag_name` UNIQUE confirmado via grep antes de T3 (AC8)
- **E0.S2 (PR #715):** tabelas `god_task_assignees` + `god_task_tag_relations` existentes no schema
- **E0.S5 (PR #719):** `ClickUpClient` disponível em `app/backend/clickup_client.py` (necessário para `_clickup_fn` default e auto-hidratação de field defs)

### Esta story bloqueia (downstream)
- **E0.S7** — `clickup_bootstrap.py` importa `apply_task_snapshot` diretamente (linha T2.1 da story S7)
- **E0.S8** — CLI de ingestão manual usa `apply_task_snapshot`
- **E1** — handlers de webhook `task_created` e `task_updated` colapsam num único caller de `apply_task_snapshot`
- **E3** — reconcile usa `apply_task_snapshot(t, source='reconcile')`

## Change Log

| Data | Versão | Descrição | Autor |
|------|--------|-----------|-------|
| 2026-05-27 | v2 | Criação do arquivo. Incorpora 4 issues HIGH/CRITICAL do QA preview-gate: I-S6-01 (diff tags M:N + UNIQUE), I-S6-02 (UPSERT-or-INSERT explícito), I-S6-03 (diff assignees por role + member_id missing + race), I-S6-04 (extra_prefer patch). 15 ACs binários + 14 tasks granulares. | River (aiox-sm) |
