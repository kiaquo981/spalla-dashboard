"""
Testes do core apply_task_snapshot (E0.S6).

Cobertura mínima (ACs 13, 14, 15) + cenários complementares de regressão:
  - AC13.1..AC13.5: 5 outcomes (created, no_op, applied, partial, dry_run)
  - AC14: idempotência 3x sem duplicatas
  - AC15: performance < 500ms em mock
  - AC10/AC11: webhook_version increment conditional
  - AC12: ValueError em source inválido antes de qualquer escrita
  - AC8: PRE-CHECK UNIQUE god_task_tags.clickup_tag_name → RuntimeError sem índice

Zero calls a Supabase live — mock obrigatório.
"""
from __future__ import annotations

import json
import os
import time
import importlib

import pytest


# ----------------------------------------------------------------------------
# Fixture loader
# ----------------------------------------------------------------------------

FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "fixtures", "clickup_task_sample.json"
)


@pytest.fixture
def fixture_task():
    with open(FIXTURE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


# ----------------------------------------------------------------------------
# MockSupaFn — registra todas as chamadas, responde por pattern matching
# ----------------------------------------------------------------------------

class _Resp(list):
    """List-like response with status_code attribute (mimics SupabaseResponse)."""

    def __init__(self, data, status_code=200):
        super().__init__(data if isinstance(data, list) else [data] if data else [])
        self.status_code = status_code

    def json(self):
        return list(self)


class MockSupaFn:
    """Records every call. Configure responses via .responses dict (method+path → list/dict)."""

    def __init__(self):
        self.calls: list[dict] = []
        self.god_tasks: dict[str, dict] = {}  # operon_id → row
        self.task_id_seq = 1000
        self.assignees: dict[tuple, dict] = {}  # (task_id, member_id, role) → row
        self.assignee_id_seq = 1
        self.tag_catalog: dict[str, dict] = {}  # clickup_tag_name → row
        self.tag_id_seq = 100
        self.tag_relations: dict[tuple, dict] = {}  # (task_id, tag_id) → row
        self.field_defs: dict[str, dict] = {}  # field_id → row
        self.field_def_id_seq = 200
        self.field_values: dict[tuple, dict] = {}  # (task_id, field_def_id) → row
        self.spalla_members: set[str] = set()  # member_ids known to exist
        self.has_unique_index = True  # AC8 default ON
        self.activity_logs: list[dict] = []
        self.webhook_version_patches: list[dict] = []

    def __call__(self, method, path, body=None, extra_prefer=None):
        self.calls.append({
            "method": method,
            "path": path,
            "body": body,
            "extra_prefer": extra_prefer,
        })
        return self._dispatch(method, path, body, extra_prefer)

    # ---------- dispatcher --------------------------------------------------

    def _dispatch(self, method, path, body, extra_prefer):
        # AC8 PRE-CHECK: pg_indexes
        if path.startswith("pg_indexes"):
            if self.has_unique_index:
                return _Resp([{
                    "indexname": "god_task_tags_clickup_tag_name_key",
                    "indexdef": "CREATE UNIQUE INDEX god_task_tags_clickup_tag_name_key ON god_task_tags USING btree (clickup_tag_name)",
                }])
            return _Resp([])

        # god_tasks UPSERT
        if path.startswith("god_tasks?on_conflict=operon_id") and method == "POST":
            operon_id = body.get("operon_id") if isinstance(body, dict) else None
            existing = self.god_tasks.get(operon_id)
            if existing is None:
                self.task_id_seq += 1
                row = {**body, "id": self.task_id_seq, "created_at": "2026-05-27T00:00:00Z", "updated_at": "2026-05-27T00:00:00Z"}
                self.god_tasks[operon_id] = row
                return _Resp([row], status_code=201)
            else:
                row = {**existing, **body, "updated_at": "2026-05-27T00:00:01Z"}
                self.god_tasks[operon_id] = row
                return _Resp([row], status_code=200)

        # god_tasks PATCH (webhook_version)
        if path.startswith("god_tasks?id=eq.") and method == "PATCH":
            self.webhook_version_patches.append({"path": path, "body": body})
            return _Resp([], status_code=204)

        # god_task_assignees SELECT
        if path.startswith("god_task_assignees?task_id=eq.") and method == "GET":
            # parse task_id and role
            task_id = _parse_filter(path, "task_id")
            role = _parse_filter(path, "role")
            rows = [
                {"member_id": mid, "role": r}
                for (tid, mid, r) in self.assignees.keys()
                if str(tid) == task_id and r == role
            ]
            return _Resp(rows)

        # spalla_members SELECT
        if path.startswith("spalla_members?id=eq.") and method == "GET":
            mid = _parse_filter(path, "id")
            if mid in self.spalla_members:
                return _Resp([{"id": mid}])
            return _Resp([])

        # god_task_assignees INSERT
        if path == "god_task_assignees" and method == "POST":
            key = (body["task_id"], body["member_id"], body["role"])
            if key in self.assignees:
                # Simulate PK conflict (idempotency check)
                return _Resp({"error": "duplicate"}, status_code=409)
            self.assignees[key] = {**body, "id": self.assignee_id_seq}
            self.assignee_id_seq += 1
            return _Resp([self.assignees[key]], status_code=201)

        # god_task_assignees DELETE
        if path.startswith("god_task_assignees?task_id=eq.") and method == "DELETE":
            tid = _parse_filter(path, "task_id")
            mid = _parse_filter(path, "member_id")
            role = _parse_filter(path, "role")
            key = (int(tid) if tid.isdigit() else tid, mid, role)
            # Try both int and str keys
            for k in list(self.assignees.keys()):
                if str(k[0]) == tid and k[1] == mid and k[2] == role:
                    del self.assignees[k]
            return _Resp([], status_code=204)

        # god_task_tags UPSERT (bulk)
        if path.startswith("god_task_tags?on_conflict=clickup_tag_name") and method == "POST":
            payload = body if isinstance(body, list) else [body]
            rows_out = []
            for item in payload:
                name = item.get("clickup_tag_name")
                if name in self.tag_catalog:
                    rows_out.append(self.tag_catalog[name])
                else:
                    self.tag_id_seq += 1
                    row = {**item, "id": self.tag_id_seq}
                    self.tag_catalog[name] = row
                    rows_out.append(row)
            return _Resp(rows_out, status_code=201)

        # god_task_tags SELECT por nome
        if path.startswith("god_task_tags?clickup_tag_name=eq.") and method == "GET":
            name = _parse_filter(path, "clickup_tag_name")
            row = self.tag_catalog.get(name)
            return _Resp([row] if row else [])

        # god_task_tag_relations SELECT
        if path.startswith("god_task_tag_relations?task_id=eq.") and method == "GET":
            tid = _parse_filter(path, "task_id")
            rows = []
            for (t, tag_id), rel in self.tag_relations.items():
                if str(t) == tid:
                    # find name
                    tag_name = None
                    for nm, tg in self.tag_catalog.items():
                        if tg["id"] == tag_id:
                            tag_name = nm
                            break
                    rows.append({
                        "tag_id": tag_id,
                        "god_task_tags": {"clickup_tag_name": tag_name} if tag_name else {},
                    })
            return _Resp(rows)

        # god_task_tag_relations INSERT
        if path == "god_task_tag_relations" and method == "POST":
            key = (body["task_id"], body["tag_id"])
            if key in self.tag_relations:
                return _Resp({"error": "duplicate"}, status_code=409)
            self.tag_relations[key] = {**body}
            return _Resp([body], status_code=201)

        # god_task_tag_relations DELETE
        if path.startswith("god_task_tag_relations?task_id=eq.") and method == "DELETE":
            tid = _parse_filter(path, "task_id")
            tagid = _parse_filter(path, "tag_id")
            for k in list(self.tag_relations.keys()):
                if str(k[0]) == tid and str(k[1]) == tagid:
                    del self.tag_relations[k]
            return _Resp([], status_code=204)

        # god_task_field_defs SELECT
        if path.startswith("god_task_field_defs?field_id=eq.") and method == "GET":
            fid = _parse_filter(path, "field_id")
            row = self.field_defs.get(fid)
            return _Resp([row] if row else [])

        # god_task_field_defs INSERT
        if path == "god_task_field_defs" and method == "POST":
            fid = body["field_id"]
            if fid not in self.field_defs:
                self.field_def_id_seq += 1
                row = {**body, "id": self.field_def_id_seq}
                self.field_defs[fid] = row
            return _Resp([self.field_defs[fid]], status_code=201)

        # god_task_field_values SELECT (current value)
        if path.startswith("god_task_field_values?task_id=eq.") and method == "GET":
            tid = _parse_filter(path, "task_id")
            fdid = _parse_filter(path, "field_def_id")
            for (t, fd), row in self.field_values.items():
                if str(t) == tid and str(fd) == fdid:
                    return _Resp([{"value_json": row.get("value_json")}])
            return _Resp([])

        # god_task_field_values UPSERT
        if path.startswith("god_task_field_values?on_conflict=") and method == "POST":
            key = (body["task_id"], body["field_def_id"])
            self.field_values[key] = {**body}
            return _Resp([body], status_code=201)

        # activity log
        if path == "god_task_activity_log" and method == "POST":
            self.activity_logs.append(body or {})
            return _Resp([body], status_code=201)

        return _Resp([], status_code=200)

    # ---------- helpers -----------------------------------------------------

    def count_writes(self):
        return sum(1 for c in self.calls if c["method"] in ("POST", "PATCH", "DELETE")
                   and not c["path"].startswith("god_task_activity_log"))

    def reset_unique_cache(self):
        import clickup_apply
        clickup_apply._UNIQUE_CHECK_DONE = False


def _parse_filter(path, key):
    """Parse PostgREST-style filter: ...&key=eq.value&... — returns value as str."""
    marker = f"{key}=eq."
    if marker not in path:
        return None
    rest = path.split(marker, 1)[1]
    return rest.split("&", 1)[0]


class MockClickupFn:
    def __init__(self):
        self.list_calls = 0

    def list_custom_fields(self, list_id):
        self.list_calls += 1
        return [
            {
                "id": "cf-no-type-002",
                "name": "MQL Bucket (from API)",
                "type": "short_text",
                "type_config": {},
            },
        ]


# ----------------------------------------------------------------------------
# Helpers de setup
# ----------------------------------------------------------------------------

def _populate_members(supa: MockSupaFn, task: dict, missing: set[str] | None = None):
    """Marca todos assignees+watchers do payload como existentes em spalla_members,
    exceto IDs em `missing`."""
    missing = missing or set()
    for m in task.get("assignees", []) + task.get("watchers", []):
        mid = str(m.get("id"))
        if mid not in missing:
            supa.spalla_members.add(mid)


# ----------------------------------------------------------------------------
# Cenário 1 — AC13.1: created
# ----------------------------------------------------------------------------

def test_apply_creates_task_on_first_call(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    result = clickup_apply.apply_task_snapshot(
        fixture_task, source="webhook",
        _supa_fn=supa, _clickup_fn=clickup,
    )

    assert result["outcome"] == "created", f"expected created, got {result}"
    # Ao menos 1 POST em god_tasks
    god_task_posts = [c for c in supa.calls
                      if c["method"] == "POST"
                      and c["path"].startswith("god_tasks?on_conflict=operon_id")]
    assert len(god_task_posts) >= 1


# ----------------------------------------------------------------------------
# Cenário 2 — AC13.2: no_op
# ----------------------------------------------------------------------------

def test_apply_noop_on_identical_second_call(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    # 1ª chamada cria
    r1 = clickup_apply.apply_task_snapshot(fixture_task, source="webhook",
                                            _supa_fn=supa, _clickup_fn=clickup)
    assert r1["outcome"] == "created"

    # 2ª chamada com mesmo payload → no_op
    r2 = clickup_apply.apply_task_snapshot(fixture_task, source="webhook",
                                            _supa_fn=supa, _clickup_fn=clickup)
    assert r2["outcome"] == "no_op", f"expected no_op on identical call, got {r2}"
    # Nenhuma escrita em filhos (assignees/tags/values)
    assert r2["assignees_diff"]["added"] == 0
    assert r2["assignees_diff"]["removed"] == 0
    assert r2["tags_diff"]["added"] == 0
    assert r2["tags_diff"]["removed"] == 0


# ----------------------------------------------------------------------------
# Cenário 3 — AC13.3: applied (novo assignee)
# ----------------------------------------------------------------------------

def test_apply_updates_on_new_assignee(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    # 1ª chamada cria
    r1 = clickup_apply.apply_task_snapshot(fixture_task, source="webhook",
                                            _supa_fn=supa, _clickup_fn=clickup)
    assert r1["outcome"] == "created"

    # Adicionar novo assignee
    new_member_id = 20099
    supa.spalla_members.add(str(new_member_id))
    modified = json.loads(json.dumps(fixture_task))
    modified["assignees"].append({"id": new_member_id, "username": "novo", "email": "n@case"})

    r2 = clickup_apply.apply_task_snapshot(modified, source="webhook",
                                            _supa_fn=supa, _clickup_fn=clickup)
    assert r2["outcome"] == "applied", f"expected applied, got {r2}"
    assert "god_task_assignees" in r2["tables_touched"]
    assert r2["assignees_diff"]["added"] >= 1


# ----------------------------------------------------------------------------
# Cenário 4 — AC13.4: partial (member missing)
# ----------------------------------------------------------------------------

def test_apply_partial_on_missing_member(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    # Marca todos EXCETO o assignee 20003
    _populate_members(supa, fixture_task, missing={"20003"})
    clickup = MockClickupFn()

    result = clickup_apply.apply_task_snapshot(
        fixture_task, source="webhook",
        _supa_fn=supa, _clickup_fn=clickup,
    )

    assert result["outcome"] == "partial", f"expected partial, got {result}"
    assert result["warnings"], "warnings should be non-empty"
    assert result["assignees_diff"]["skipped_missing_member"] >= 1
    # O member ausente deve aparecer em algum warning
    joined = "\n".join(result["warnings"])
    assert "20003" in joined


# ----------------------------------------------------------------------------
# Cenário 5 — AC13.5: dry_run zero writes
# ----------------------------------------------------------------------------

def test_apply_dry_run_zero_writes(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    result = clickup_apply.apply_task_snapshot(
        fixture_task, source="bootstrap", dry_run=True,
        _supa_fn=supa, _clickup_fn=clickup,
    )

    # tables_touched=[] e zero writes
    assert result["tables_touched"] == [], f"expected [], got {result['tables_touched']}"
    writes = supa.count_writes()
    assert writes == 0, f"expected zero writes, recorded {writes}: {[c for c in supa.calls if c['method'] != 'GET']}"


# ----------------------------------------------------------------------------
# AC14 — Idempotência 3x
# ----------------------------------------------------------------------------

def test_apply_idempotent_three_calls(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    for i in range(3):
        clickup_apply.apply_task_snapshot(fixture_task, source="webhook",
                                          _supa_fn=supa, _clickup_fn=clickup)

    # Contagem de assignees: exatamente 3 (assignees) + 2 (watchers) = 5
    n_assignee = sum(1 for k in supa.assignees if k[2] == "assignee")
    n_watcher = sum(1 for k in supa.assignees if k[2] == "watcher")
    assert n_assignee == 3, f"expected 3 assignees, got {n_assignee}"
    assert n_watcher == 2, f"expected 2 watchers, got {n_watcher}"

    # Tag relations: 4 tags
    assert len(supa.tag_relations) == 4, f"expected 4 tag_relations, got {len(supa.tag_relations)}"

    # Tag catálogo: exatamente 4 entradas (sem duplicata por nome)
    assert len(supa.tag_catalog) == 4, f"expected 4 tag catalog entries, got {len(supa.tag_catalog)}"


# ----------------------------------------------------------------------------
# AC15 — Performance < 500ms
# ----------------------------------------------------------------------------

def test_apply_performance_under_500ms(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    t0 = time.monotonic()
    clickup_apply.apply_task_snapshot(fixture_task, source="webhook",
                                      _supa_fn=supa, _clickup_fn=clickup)
    elapsed = time.monotonic() - t0

    assert elapsed < 0.5, f"apply took {elapsed*1000:.0f}ms (budget 500ms)"


# ----------------------------------------------------------------------------
# AC12 — ValueError em source inválido (antes de qualquer escrita)
# ----------------------------------------------------------------------------

def test_apply_invalid_source_raises_valueerror(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    clickup = MockClickupFn()

    with pytest.raises(ValueError, match="source must be one of"):
        clickup_apply.apply_task_snapshot(
            fixture_task, source="invalid",
            _supa_fn=supa, _clickup_fn=clickup,
        )

    assert len(supa.calls) == 0, f"expected zero calls after ValueError, got {len(supa.calls)}"


# ----------------------------------------------------------------------------
# AC10 — webhook source incrementa webhook_version
# ----------------------------------------------------------------------------

def test_apply_webhook_increments_version(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    clickup_apply.apply_task_snapshot(fixture_task, source="webhook",
                                      _supa_fn=supa, _clickup_fn=clickup)
    assert len(supa.webhook_version_patches) >= 1, "expected webhook_version PATCH"


# ----------------------------------------------------------------------------
# AC10 — reconcile/bootstrap NÃO incrementam webhook_version
# ----------------------------------------------------------------------------

def test_apply_reconcile_no_version_increment(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    clickup_apply.apply_task_snapshot(fixture_task, source="reconcile",
                                      _supa_fn=supa, _clickup_fn=clickup)
    assert len(supa.webhook_version_patches) == 0, "reconcile must not increment webhook_version"


def test_apply_bootstrap_no_version_increment(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    clickup_apply.apply_task_snapshot(fixture_task, source="bootstrap",
                                      _supa_fn=supa, _clickup_fn=clickup)
    assert len(supa.webhook_version_patches) == 0, "bootstrap must not increment webhook_version"


# ----------------------------------------------------------------------------
# AC11 — manual source aceito + NÃO incrementa webhook_version
# ----------------------------------------------------------------------------

def test_apply_manual_source_no_version_increment(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    # Não levanta ValueError
    result = clickup_apply.apply_task_snapshot(fixture_task, source="manual",
                                                _supa_fn=supa, _clickup_fn=clickup)
    assert result["outcome"] in ("created", "applied", "no_op", "partial")
    assert len(supa.webhook_version_patches) == 0, "manual must not increment webhook_version"


# ----------------------------------------------------------------------------
# AC8 — PRE-CHECK UNIQUE ausente → RuntimeError
# ----------------------------------------------------------------------------

def test_pre_check_is_no_op_after_f03_fix(fixture_task):
    """F-03 fix (QA gate PR #722 round 2):
    PRE-CHECK runtime virou no-op porque GET pg_indexes via PostgREST não
    funciona (schema pg_catalog não exposto). Validação de UNIQUE é
    responsabilidade da migration PR #720 + Runbook §Bootstrap.

    Este teste garante que o apply NÃO raise RuntimeError mesmo se o "mock
    schema" indica que UNIQUE está ausente — comportamento esperado pós-fix.
    """
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    supa.has_unique_index = False  # simulava PR #720 não aplicado — irrelevante agora
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    # Não deve mais raise — PRE-CHECK é no-op
    result = clickup_apply.apply_task_snapshot(
        fixture_task, source="webhook",
        _supa_fn=supa, _clickup_fn=clickup,
    )
    assert result['outcome'] in ('created', 'applied', 'partial')


# ----------------------------------------------------------------------------
# F-02 fix (QA gate PR #722 round 2): regression guard schema activity_log
# ----------------------------------------------------------------------------

def test_activity_log_insert_schema_regression(fixture_task):
    """Regression guard pro BR-2 + F-02: garante que o INSERT em
    god_task_activity_log usa SOMENTE as colunas que existem no schema real
    (SPEC §2.2 + PR #715). Sem este teste, mock complacente aceita schema
    errado e bugs como o BR-2 original (4 colunas inexistentes) passam.

    Schema canônico de god_task_activity_log:
        id, task_id, clickup_task_id, event_type, event_id (UNIQUE),
        source, payload (JSONB), received_at, processed_at, outcome,
        error, latency_ms

    Colunas PROIBIDAS (regressão BR-2):
        operon_id, duration_ms, tables_touched, metadata
    """
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    clickup_apply.apply_task_snapshot(
        fixture_task, source="webhook",
        _supa_fn=supa, _clickup_fn=clickup,
    )

    # Capturar o INSERT em god_task_activity_log
    activity_calls = [
        c for c in supa.calls
        if c.get('path') == 'god_task_activity_log' and c.get('method') == 'POST'
    ]
    assert len(activity_calls) == 1, f"esperado 1 INSERT em activity_log, got {len(activity_calls)}"

    body = activity_calls[0].get('body') or {}

    # Keys obrigatórias presentes
    required_keys = {
        'task_id', 'clickup_task_id', 'event_type', 'event_id',
        'source', 'outcome', 'latency_ms', 'payload',
    }
    missing = required_keys - set(body.keys())
    assert not missing, f"keys obrigatórias ausentes: {missing}"

    # Keys PROIBIDAS (regressão BR-2 — colunas que NÃO existem em god_task_activity_log)
    forbidden_keys = {'operon_id', 'duration_ms', 'tables_touched', 'metadata'}
    leaked = forbidden_keys & set(body.keys())
    assert not leaked, f"BR-2 REGRESSION — colunas inexistentes no body: {leaked}"

    # Validar tipos/valores específicos
    assert body['event_type'] == 'apply_task_snapshot'
    assert body['source'] == 'webhook'
    assert body['outcome'] in ('created', 'applied', 'no_op', 'partial')
    assert isinstance(body['payload'], dict)
    assert isinstance(body['latency_ms'], int)
    # tables_touched + diffs ficam DENTRO de payload, não como colunas
    assert 'tables_touched' in body['payload']
    # event_id formato canônico (apply:{source}:{operon_id}:{monotonic_ns})
    assert body['event_id'].startswith('apply:webhook:')


def test_god_tasks_insert_schema_regression(fixture_task):
    """E0.S10 regression guard: garante que INSERT em god_tasks usa SOMENTE
    colunas que existem no schema real. Bug descoberto 2026-05-28: bootstrap
    real escreveu 0 rows porque body usava 'name' (correto: 'titulo'),
    'folder_id' (não existe), 'date_created'/'date_updated' (criadas auto
    como created_at/updated_at). PostgREST retornava 400 silencioso, counter
    incrementava, banco ficava vazio.

    Schema canônico de god_tasks (sql/migrations/07 + PR #714):
        Base: id, titulo, descricao, status, prioridade, responsavel, acompanhante,
              mentorado_id, mentorado_nome, data_inicio, data_fim, space_id, list_id,
              parent_task_id, tags, fonte, doc_link, created_at, updated_at, created_by,
              operon_id, clickup_url, clickup_synced_at
        PR #714: due_date_ts, start_date_ts, time_estimate_ms, time_spent_ms, archived,
                 clickup_status_id, clickup_status_label, clickup_list_id,
                 clickup_folder_id, clickup_parent_id, last_event_id, webhook_version

    Colunas PROIBIDAS (regressão E0.S10):
        name, folder_id, date_created, date_updated
    """
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    clickup_apply.apply_task_snapshot(
        fixture_task, source="webhook",
        _supa_fn=supa, _clickup_fn=clickup,
    )

    # Capturar o INSERT em god_tasks
    task_calls = [
        c for c in supa.calls
        if c.get('path', '').startswith('god_tasks?on_conflict=operon_id')
        and c.get('method') == 'POST'
    ]
    assert len(task_calls) >= 1, f"esperado pelo menos 1 INSERT em god_tasks, got {len(task_calls)}"

    body = task_calls[0].get('body') or {}

    # Keys obrigatórias presentes
    required_keys = {'operon_id', 'titulo', 'fonte'}
    missing = required_keys - set(body.keys())
    assert not missing, f"keys obrigatórias ausentes em god_tasks INSERT: {missing}"

    # Keys PROIBIDAS (regressão E0.S10 — colunas que NÃO existem)
    forbidden_keys = {'name', 'folder_id', 'date_created', 'date_updated'}
    leaked = forbidden_keys & set(body.keys())
    assert not leaked, (
        f"E0.S10 REGRESSION — colunas inexistentes em god_tasks INSERT: {leaked}. "
        f"Use 'titulo' (não 'name'), 'clickup_folder_id' (não 'folder_id'), "
        f"e remova date_created/date_updated (created_at/updated_at são auto)."
    )

    # Validar tipos/valores específicos
    assert body['operon_id'] == str(fixture_task['id'])
    assert body['titulo'] == fixture_task.get('name')
    assert body['fonte'] == 'webhook'


# ----------------------------------------------------------------------------
# AC9 — Custom fields: ramo com 'type' no payload (auto-hidratação local)
# ----------------------------------------------------------------------------

def test_apply_custom_field_hydration_from_payload(fixture_task):
    import clickup_apply
    clickup_apply._UNIQUE_CHECK_DONE = False

    supa = MockSupaFn()
    _populate_members(supa, fixture_task)
    clickup = MockClickupFn()

    clickup_apply.apply_task_snapshot(fixture_task, source="webhook",
                                      _supa_fn=supa, _clickup_fn=clickup)

    # Field com 'type' → hidrata sem chamar list_custom_fields
    # Field sem 'type' → chama list_custom_fields uma vez
    assert "cf-with-type-001" in supa.field_defs
    # cf-no-type-002 deve ter sido hidratado via API
    assert clickup.list_calls >= 1, "expected list_custom_fields fallback for field without type"
    assert "cf-no-type-002" in supa.field_defs
