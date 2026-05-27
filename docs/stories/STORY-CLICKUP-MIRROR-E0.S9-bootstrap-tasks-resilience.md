---
id: E0.S9
epic: EPIC-CLICKUP-MIRROR-E0-2026-05-26
titulo: "Bootstrap tasks resilience — checkpoint por list, pre-phase checkpoint, supabase_request timeout"
iniciativa: "ClickUp → Spalla Mirror 100% (One-Way Passive)"
data: 2026-05-27
autor: Orion (aiox-master)
status: Ready
prioridade: Critical
estimativa: "2-3 horas"
depende_de: PRs #719, #722, #723 mergeadas (E0.S5/S6/S7)
bloqueia: bootstrap real workspace Allin + qualquer fase longa em prod (reconcile E3, replay)
---

# E0.S9 — Bootstrap tasks resilience

## Histórico

| Versão | Data | Resumo |
|--------|------|--------|
| v1.0 | 2026-05-27 | Story criada após dry-run real `bd53e6a4` travar 14+min em `_phase_tasks` sem checkpoint nem timeout. Workaround `scope=structure_only` validou caminho curto (`61474123` finished em 3min). |

## Contexto

Primeiro dry-run real em prod (2026-05-27 15:49 UTC) contra workspace Allin (8 members, 4 spaces, 16 folders, 118 lists, 226 views, 1730 field_defs) confirmou estrutura mas a fase `tasks` **travou silenciosamente**:
- `last_run_at` cravado em `15:52:31` (fim de field_defs)
- `current_phase` não atualizou pra `tasks`
- `last_error=null` (nada caiu em try/except)
- Container Railway permaneceu ACTIVE — thread Python zumbi

Causa-raiz combinada (memória `feedback-bootstrap-tasks-phase-sem-checkpoint-trava`):

1. **`_phase_tasks` faz checkpoint só a cada 500 tasks.** Em workspace com ~41 tasks/list (118 lists × 4823 tasks), nenhuma list atinge 500 → nenhum checkpoint intermediário dispara.
2. **`_run_phase` envolve `body()` num try mas só faz `_upsert_sync_state` DEPOIS do body retornar** — entre fim de field_defs e primeiro checkpoint de tasks, observabilidade externa zero.
3. **`supabase_request` sem timeout** — se SELECT pendura (network blip, PostgREST slow, rate limit oculto), thread inteira trava sem trigger.
4. Em dry_run, `apply_task_snapshot` ainda faz SELECTs (pra calcular diffs) — ~24k requests Supabase pra workspace Allin.

## Acceptance Criteria

**AC1** — `_run_phase` faz **pre-checkpoint** (current_phase=<novo>, outcome='running') ANTES de chamar `body()`. Verifiável: spy_fn registra UPSERT com `current_phase='tasks'` ANTES do primeiro task ser processado.

**AC2** — `_phase_tasks` faz checkpoint **POR LIST** (não por 500 tasks). Verifiável: pra workspace com N lists, pelo menos N upserts em `god_clickup_sync_state` aparecem durante a fase.

**AC3** — Mesma cadência aplicada a `_phase_comments_time` e `_phase_attachments_queued` (checkpoint por task processada em batches de 50, ou por list — escolher menor unidade segura).

**AC4** — `supabase_request` em `14-APP-server.py` aceita parâmetro opcional `timeout=N` (default 30s) que é passado pro `urllib.request.urlopen`. Sem timeout = trava potencial.

**AC5** — Counter intermediário pra observabilidade: `counters` ganha campos `lists_processed`, `tasks_processed` que atualizam a cada checkpoint. Permite observador externo calcular ETA.

**AC6** — `last_run_at` nunca fica >120s sem update durante fase ativa. Verificável via teste de integração mock (simular workspace com 10 lists, esperar checkpoint a cada list).

**AC7** — Bootstrap real (dry_run=false) e dry_run em workspace Allin terminam em <30min sem travar (validado pós-deploy).

**AC8** — Pytest cobre: pre-phase checkpoint, checkpoint por list, timeout em supabase_request (mock urlopen lançando socket.timeout), counters['lists_processed'] crescendo monotonicamente.

## Tasks

- [ ] Branch `fix/bootstrap-tasks-resilience` a partir de `upstream/main`
- [ ] Editar `app/backend/clickup_bootstrap.py`:
  - [ ] T1: `_run_phase` faz `_upsert_sync_state` ANTES de `body()` com `current_phase=phase_name`
  - [ ] T2: `_phase_tasks` chama `_upsert_sync_state` DENTRO do for de lists (após cada list processar)
  - [ ] T3: `_phase_comments_time` chama checkpoint a cada 50 tasks processadas
  - [ ] T4: `_phase_attachments_queued` chama checkpoint a cada 50 attachments
  - [ ] T5: Counters ganha `lists_processed` (incrementa por list em tasks/comments/etc)
- [ ] Editar `app/backend/14-APP-server.py`:
  - [ ] T6: `supabase_request` aceita `timeout=30` opcional, repassa pro `urlopen`
- [ ] Editar `tests/test_clickup_bootstrap.py`:
  - [ ] T7: Adicionar `test_run_phase_pre_checkpoint` — verifica que current_phase é atualizado ANTES do body
  - [ ] T8: Adicionar `test_phase_tasks_checkpoints_per_list` — mock 10 lists × 5 tasks cada, assert 10 upserts
  - [ ] T9: Adicionar `test_supabase_request_respects_timeout` — mock urlopen lança socket.timeout, espera exception capturada
- [ ] Rodar pytest local — esperado 31/31+ verde
- [ ] Commit `feat(clickup-mirror): E0.S9 bootstrap tasks resilience (checkpoint + timeout)`
- [ ] Push upstream + PR same-repo

## Dev Notes

**Sobre pre-checkpoint:** o padrão correto pra long-running phases é "show me you're working" via update frequente. 5min sem update no Supabase é o limiar de paciência razoável — `_phase_tasks` em workspace de 5k tasks com 90 req/min ClickUp limit pode rodar 30-60min, mas com checkpoint por list (118 ticks), nunca passa de 30s sem update.

**Sobre timeout:** `supabase_request` é o ponto único de tráfego DB — sem timeout, qualquer hiccup de rede ou PostgREST slow query congela toda a aplicação. 30s default é razoável; pode ser overridden quando necessário (ex: full table COUNT em tabela grande).

**Sobre observabilidade:** counters['lists_processed'] = N permite operador calcular `ETA = (total_lists - N) * avg_per_list_time`. Sem isso, "running" sem progresso visível parece travado mesmo quando vivo.

**Backward-compat:** mudanças são aditivas — não quebram nada existente. Pytest atual 28/28 deve continuar verde.

## Testing requirements

```python
# test_run_phase_pre_checkpoint
def test_pre_checkpoint_before_body():
    supa_calls = []
    def spy_fn(method, path, body=None, **kw):
        supa_calls.append({'path': path, 'body': body})
        return []
    body_calls = []
    def fake_body():
        # Quando body roda, já deve haver 1 upsert com current_phase='test'
        body_calls.append(True)
        return 0
    _run_phase('test', fake_body, ..., _supa_fn=spy_fn)
    # Asserts: primeiro upsert ocorre ANTES do body
    first_upsert_idx = next(i for i, c in enumerate(supa_calls) if 'god_clickup_sync_state' in c['path'])
    assert first_upsert_idx == 0  # antes do body
    assert supa_calls[0]['body']['metadata']['current_phase'] == 'test'
```

## Rollback

`git revert <SHA>` da PR. Restaura estado anterior (com bug, mas funcional pra `scope=structure_only` que já validou). Nenhuma mudança de schema, nenhuma migration.

## Dependencies

- Requer PRs E0 mergeadas (`#714` a `#724`) — feito
- Bloqueia: bootstrap REAL (workspace Allin completo) + qualquer fase longa em prod (E3 reconcile, E5 frontend long-poll, etc)

## DoD

- [ ] AC1-AC8 verificados
- [ ] Pytest 31+ verde (28 prévios + 3+ novos)
- [ ] PR mergeada em main
- [ ] Railway re-deployou OK (healthcheck 200)
- [ ] Dry-run scope=full em prod completa em <30min sem travar
- [ ] Story de bootstrap REAL (E0.S10 hipotética OU re-dispatch do E0.S7) executa e popula god_tasks
