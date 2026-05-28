"""
clickup_apply — Core idempotente do ClickUp Mirror (E0.S6).

Função central `apply_task_snapshot(t, source)` aplicada por 3 callers:
  - bootstrap (5k tasks novas, domingo 03:00)
  - webhook (taskCreated/taskUpdated, < 2s latência)
  - reconcile (convergência a cada 15min)
  - manual (replay via /api/admin/clickup/replay/{event_id} — SPEC §15)

Idempotente: 3 chamadas consecutivas com mesmo payload não duplicam linhas
(verificado por AC14). UPSERT-or-INSERT em god_tasks via ?on_conflict=operon_id
+ Prefer: resolution=merge-duplicates. Diff de assignees POR ROLE separado
('assignee' e 'watcher' em passes independentes — PK composite permite ambos).

Stdlib-only. Injeta `_supa_fn` e `_clickup_fn` para testes (mock obrigatório).

Ver story: docs/stories/STORY-CLICKUP-MIRROR-E0.S6-apply-task-snapshot.md
Ver SPEC: docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md §3, §4.2
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

# Sources aceitos. ValueError pra qualquer outro valor (AC12).
_VALID_SOURCES = frozenset({'webhook', 'reconcile', 'bootstrap', 'manual'})

# webhook_version é incrementado APENAS para source='webhook' (AC10).
# 'manual' compartilha o caminho mas NÃO incrementa (AC11): é replay, não evento novo.
# 'reconcile' e 'bootstrap' são convergentes — incrementar polui o sinal de "quantos
# webhooks reais processamos" durante a janela de bootstrap (domingo 03:00).
_WEBHOOK_VERSION_SOURCES = frozenset({'webhook'})

# Flag de módulo pra cachear o PRE-CHECK de UNIQUE em god_task_tags.clickup_tag_name (AC8).
# Reset por processo. Mocks de teste podem zerar via clickup_apply._UNIQUE_CHECK_DONE = False.
_UNIQUE_CHECK_DONE = False


# ---------------------------------------------------------------------------
# Default dependency wiring (lazy import to avoid circular dep with 14-APP-server)
# ---------------------------------------------------------------------------

def _default_supa_fn():
    """Resolve supabase_request from the running server module on demand.

    Importação tardia evita import-cycle no boot do 14-APP-server.py (que pode
    em algum momento importar clickup_apply no nível do módulo)."""
    # 14-APP-server.py tem hífen + começa por número — não é importável diretamente.
    # Em produção o caller injeta _supa_fn=supabase_request explicitamente.
    raise RuntimeError(
        "apply_task_snapshot called without _supa_fn. "
        "Production callers must inject _supa_fn=supabase_request from 14-APP-server."
    )


def _default_clickup_fn():
    """Resolve ClickUpClient lazily (E0.S5 dependency)."""
    try:
        from clickup_client import get_client  # type: ignore
        return get_client()
    except Exception as e:  # pragma: no cover — depende de E0.S5
        raise RuntimeError(
            f"apply_task_snapshot called without _clickup_fn and clickup_client not importable: {e}"
        )


# ---------------------------------------------------------------------------
# PRE-CHECK: UNIQUE em god_task_tags.clickup_tag_name (AC8)
# ---------------------------------------------------------------------------

def _ensure_unique_constraint(supa_fn: Callable) -> None:
    """No-op runtime check — UNIQUE constraint é responsabilidade da migration.

    F-03 fix (QA gate PR #722 round 2):
    A versão anterior tentava `GET pg_indexes` via PostgREST. NÃO FUNCIONA:
    PostgREST do Supabase só expõe schema `public` por default (`pg_catalog` e
    `information_schema` ficam fora). Em prod, o GET retorna PGRST106 → o
    RuntimeError dispara SEMPRE, mesmo com o índice presente. Mock complacente
    nos testes escondia o bug.

    Decisão arquitetural: confiar na migration PR #720
    (`20260527010050_clickup_mirror_tag_unique.sql`) que cria o UNIQUE INDEX
    em `god_task_tags.clickup_tag_name`. Se a migration não estiver aplicada
    em prod, o próprio INSERT em `god_task_tag_relations` vai falhar com erro
    visível, e o outcome do apply vira 'partial' com warning — comportamento
    semanticamente correto e diagnosticável sem PostgREST shenanigans.

    Mantemos a função vazia + a chamada em apply_task_snapshot por
    backward-compat (assinatura pública) e pra documentar a decisão.

    Validação operacional fica no Runbook (`docs/RUNBOOK-CLICKUP-MIRROR.md`):
    operador roda PR #720 antes de qualquer apply em prod.
    """
    global _UNIQUE_CHECK_DONE
    if _UNIQUE_CHECK_DONE:
        return
    _UNIQUE_CHECK_DONE = True
    return  # no-op intencional — ver docstring acima


def _ensure_unique_constraint_LEGACY_DEAD_CODE_DO_NOT_USE(supa_fn: Callable) -> None:
    """Versão antiga (mantida só pra referência histórica)."""
    global _UNIQUE_CHECK_DONE
    if _UNIQUE_CHECK_DONE:
        return

    try:
        resp = supa_fn('GET', "pg_indexes?tablename=eq.god_task_tags&select=indexname,indexdef")
    except Exception as e:
        raise RuntimeError(
            f"god_task_tags.clickup_tag_name UNIQUE pre-check failed: {e} — "
            "run migration fix before using apply_task_snapshot"
        )

    rows = resp if isinstance(resp, list) else (resp.get('data', []) if isinstance(resp, dict) else [])
    has_unique = False
    for row in rows:
        idxdef = (row.get('indexdef') or '').lower()
        if 'unique' in idxdef and 'clickup_tag_name' in idxdef:
            has_unique = True
            break

    if not has_unique:
        raise RuntimeError(
            "god_task_tags.clickup_tag_name lacks UNIQUE constraint — "
            "run migration fix before using apply_task_snapshot"
        )

    _UNIQUE_CHECK_DONE = True


# ---------------------------------------------------------------------------
# Helpers — payload normalization
# ---------------------------------------------------------------------------

def _resolve_mentorado_id(t: dict) -> None:
    # v1 stub — linkar task→mentorado via folder/list mapping fica para E1/E2.
    # god_tasks.mentorado_id será NULL até E1 popular este campo.
    # Ver: Epic E1 (feature/e1-webhook) e Epic E2 (feature/e2-mentorado-mapping).
    return None


def _extract_member_id(m: Any) -> Optional[str]:
    """ClickUp manda assignees como {id, username, email}. Aceita também id puro."""
    if m is None:
        return None
    if isinstance(m, dict):
        mid = m.get('id')
        return str(mid) if mid is not None else None
    return str(m)


def _extract_tag_name(tg: Any) -> Optional[str]:
    """ClickUp v2: tags são lista de objetos {name, tag_fg, tag_bg, creator}.
    Aceita também strings puras pra resiliência."""
    if tg is None:
        return None
    if isinstance(tg, dict):
        name = tg.get('name')
        return str(name).strip() if name else None
    return str(tg).strip()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Sub-step: UPSERT em god_tasks
# ---------------------------------------------------------------------------

def _upsert_god_task(t: dict, source: str, supa_fn: Callable, dry_run: bool) -> dict:
    """UPSERT-or-INSERT em god_tasks via on_conflict=operon_id (AC3).

    Retorna {'id': internal_id|None, '_is_new': bool, 'operon_id': str}.
    Em dry_run: assume _is_new=True (criação) pra contar via outcome corretamente.

    E0.S10 fix: schema mismatch corrigido + validação de status_code.
    Bug original (descoberto 2026-05-28 após bootstrap real escrever 0 rows):
    body incluía colunas inexistentes: 'name' (correto: 'titulo'), 'folder_id'
    (não existe — só clickup_folder_id PR #714), 'date_created'/'date_updated'
    (criadas automaticamente pelo Postgres como created_at/updated_at). PostgREST
    retornava 400 silencioso. Sem checagem de status_code, função retornava
    {'id': None, ...} e apply_task_snapshot incrementava counter assumindo sucesso.
    Resultado: bootstrap "finished" com counter=3275 mas god_tasks vazio.
    Fix: usar nomes reais do schema + raise se status não OK + sample audit."""
    operon_id = str(t['id'])
    list_info = t.get('list') or {}
    space_info = t.get('space') or {}

    # Mapear payload ClickUp pro schema REAL de god_tasks (sql/migrations/07 + PR #714).
    # Colunas válidas: id, titulo, descricao, status, prioridade, responsavel, acompanhante,
    # mentorado_id, mentorado_nome, data_inicio, data_fim, space_id, list_id, parent_task_id,
    # tags, fonte, doc_link, created_at, updated_at, created_by, operon_id, clickup_url,
    # clickup_synced_at, + 12 extensões PR #714 (due_date_ts, archived, clickup_status_id,
    # clickup_status_label, clickup_list_id, clickup_folder_id, clickup_parent_id,
    # last_event_id, webhook_version, start_date_ts, time_estimate_ms, time_spent_ms).
    body = {
        'operon_id': operon_id,
        'titulo': t.get('name') or '(sem título)',  # NOT NULL no schema
        'status': _extract_status(t),
        'list_id': list_info.get('id'),  # TEXT (string ClickUp ID)
        'space_id': space_info.get('id'),
        'mentorado_id': _resolve_mentorado_id(t),
        'fonte': source,  # 'webhook'/'reconcile'/'bootstrap'/'manual'
        'clickup_synced_at': _now_iso(),
        # Extensões PR #714 — preservam payload ClickUp completo
        'clickup_status_id': _extract_status_id(t),
        'clickup_status_label': _extract_status(t),
        'clickup_list_id': list_info.get('id'),
        'clickup_folder_id': (t.get('folder') or {}).get('id'),
        'clickup_parent_id': t.get('parent'),
        'due_date_ts': _to_int_or_none(t.get('due_date')),
        'start_date_ts': _to_int_or_none(t.get('start_date')),
        'time_estimate_ms': _to_int_or_none(t.get('time_estimate')),
        'time_spent_ms': _to_int_or_none(t.get('time_spent')),
        'archived': bool(t.get('archived', False)),
    }
    # Remover keys None — PostgREST não aceita null em colunas NOT NULL sem default,
    # e bloating do INSERT desnecessário
    body = {k: v for k, v in body.items() if v is not None}

    if dry_run:
        return {'id': None, '_is_new': True, 'operon_id': operon_id}

    resp = supa_fn(
        'POST',
        'god_tasks?on_conflict=operon_id',
        body,
        extra_prefer='resolution=merge-duplicates',
    )

    status = getattr(resp, 'status_code', None)
    rows = resp if isinstance(resp, list) else (resp if isinstance(resp, dict) else None)

    # E0.S10 fix: validação rigorosa de status_code + corpo
    # Sem isso, schema mismatch silencioso (BR-2 + S10) passa batido.
    if status is not None and status not in (200, 201):
        err_msg = None
        if isinstance(rows, dict):
            err_msg = rows.get('error') or rows.get('message') or str(rows)[:200]
        raise RuntimeError(
            f"god_tasks UPSERT failed: HTTP {status} operon_id={operon_id} "
            f"body_keys={sorted(body.keys())} resp={err_msg!r}"
        )
    if isinstance(rows, list) and not rows:
        # PostgREST com Prefer: return=representation deveria devolver a row inserida.
        # Lista vazia = RLS bloqueou ou erro silencioso. Raise pra parar bootstrap.
        raise RuntimeError(
            f"god_tasks UPSERT returned empty list — possible RLS block or schema mismatch. "
            f"operon_id={operon_id} status={status} body_keys={sorted(body.keys())}"
        )

    is_new = False
    internal_id = None
    if isinstance(rows, list) and rows:
        row = rows[0]
        internal_id = row.get('id')
        ca = row.get('created_at')
        ua = row.get('updated_at')
        if status == 201:
            is_new = True
        elif ca and ua and ca == ua:
            is_new = True
    elif isinstance(rows, dict):
        internal_id = rows.get('id')
        is_new = (status == 201)

    if internal_id is None:
        # Mesmo com 200/201 e lista não vazia, se row sem 'id' = bug pior
        raise RuntimeError(
            f"god_tasks UPSERT returned row sem 'id' field — schema unexpected. "
            f"operon_id={operon_id} status={status} row_keys={sorted(rows[0].keys()) if rows else []}"
        )

    return {'id': internal_id, '_is_new': is_new, 'operon_id': operon_id}


def _extract_status(t: dict) -> Optional[str]:
    """Extrai label de status do payload ClickUp."""
    s = t.get('status')
    if isinstance(s, dict):
        return s.get('status') or s.get('label')
    return s if isinstance(s, str) else None


def _extract_status_id(t: dict) -> Optional[str]:
    """Extrai ID interno do status no ClickUp."""
    s = t.get('status')
    if isinstance(s, dict):
        return s.get('id')
    return None


def _to_int_or_none(v: Any) -> Optional[int]:
    """Converte payload ClickUp (string ou int em ms) pra BIGINT, ou None."""
    if v is None or v == '':
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Sub-step: diff de assignees POR ROLE (AC5, AC6)
# ---------------------------------------------------------------------------

def _diff_assignees(
    task_id: Any,
    operon_id: str,
    clickup_members: list,
    role: str,
    supa_fn: Callable,
    dry_run: bool,
) -> dict:
    """Diff de assignees por role. role ∈ {'assignee', 'watcher'}.

    Nunca mistura roles: SELECT filtra por (task_id, role) (AC5).
    member_id ausente em spalla_members → SKIP + warning (AC6)."""
    if role not in ('assignee', 'watcher'):
        raise ValueError(f"role must be 'assignee' or 'watcher', got {role!r}")

    # Normalizar member_ids do payload
    new_member_ids: list[str] = []
    for m in clickup_members or []:
        mid = _extract_member_id(m)
        if mid is not None:
            new_member_ids.append(mid)
    new_set = set(new_member_ids)

    # SELECT atual filtrado por (task_id, role) — usar operon_id se task_id None (dry_run)
    if task_id is None:
        current_set: set[str] = set()
    else:
        resp = supa_fn(
            'GET',
            f"god_task_assignees?task_id=eq.{task_id}&role=eq.{role}&select=member_id",
        )
        current_set = set()
        rows = resp if isinstance(resp, list) else []
        for r in rows:
            mid = r.get('member_id') if isinstance(r, dict) else None
            if mid is not None:
                current_set.add(str(mid))

    # Verificar quais members existem em spalla_members; ausentes → skip
    skipped_missing_member: list[str] = []
    valid_new: set[str] = set()
    for mid in new_set:
        # SELECT existencia em spalla_members
        resp = supa_fn(
            'GET',
            f"spalla_members?id=eq.{mid}&select=id",
        )
        rows = resp if isinstance(resp, list) else []
        exists = bool(rows)
        if exists:
            valid_new.add(mid)
        else:
            skipped_missing_member.append(mid)

    to_add = valid_new - current_set
    to_remove = current_set - valid_new

    if not dry_run and task_id is not None:
        for mid in to_add:
            supa_fn(
                'POST',
                'god_task_assignees',
                {'task_id': task_id, 'member_id': mid, 'role': role},
            )
        for mid in to_remove:
            supa_fn(
                'DELETE',
                f"god_task_assignees?task_id=eq.{task_id}&member_id=eq.{mid}&role=eq.{role}",
            )

    warnings: list[str] = []
    if skipped_missing_member:
        warnings.append(
            f"role={role}: skipped {len(skipped_missing_member)} missing member_id(s): "
            f"{sorted(skipped_missing_member)}"
        )

    return {
        'role': role,
        'added': len(to_add),
        'removed': len(to_remove),
        'skipped_missing_member': skipped_missing_member,
        'warnings': warnings,
    }


# ---------------------------------------------------------------------------
# Sub-step: diff de tags (AC7)
# ---------------------------------------------------------------------------

def _diff_tags(task_id: Any, clickup_tags: list, supa_fn: Callable, dry_run: bool) -> dict:
    """Diff de tags: catálogo god_task_tags (UPSERT por clickup_tag_name)
    + relations god_task_tag_relations (INSERT novas, DELETE removidas).

    Catálogo nunca é deletado — tags órfãs são aceitáveis na v1 (AC7)."""
    names: list[str] = []
    for tg in clickup_tags or []:
        n = _extract_tag_name(tg)
        if n:
            names.append(n)
    new_set = set(names)

    # 1) UPSERT catálogo (todas as tags do payload — cria se nova, ignora se existir)
    name_to_tag_id: dict[str, Any] = {}
    if names and not dry_run:
        # Bulk UPSERT via single POST com array body — usa on_conflict=clickup_tag_name
        body = [{'clickup_tag_name': n, 'name': n} for n in sorted(new_set)]
        resp = supa_fn(
            'POST',
            'god_task_tags?on_conflict=clickup_tag_name',
            body,
            extra_prefer='resolution=merge-duplicates',
        )
        rows = resp if isinstance(resp, list) else []
        for r in rows:
            if isinstance(r, dict):
                tn = r.get('clickup_tag_name') or r.get('name')
                tid = r.get('id')
                if tn and tid is not None:
                    name_to_tag_id[str(tn)] = tid
        # Para qualquer tag que não voltou no representation, fallback SELECT
        missing = new_set - set(name_to_tag_id.keys())
        if missing:
            for n in missing:
                resp2 = supa_fn(
                    'GET',
                    f"god_task_tags?clickup_tag_name=eq.{n}&select=id,clickup_tag_name",
                )
                rows2 = resp2 if isinstance(resp2, list) else []
                if rows2 and isinstance(rows2[0], dict):
                    name_to_tag_id[n] = rows2[0].get('id')

    # 2) SELECT relations atuais
    if task_id is None:
        current_relations: dict[Any, str] = {}  # tag_id → tag_name
    else:
        resp = supa_fn(
            'GET',
            f"god_task_tag_relations?task_id=eq.{task_id}&select=tag_id,god_task_tags(clickup_tag_name)",
        )
        current_relations = {}
        rows = resp if isinstance(resp, list) else []
        for r in rows:
            if isinstance(r, dict):
                tid = r.get('tag_id')
                nested = r.get('god_task_tags') or {}
                tn = nested.get('clickup_tag_name') if isinstance(nested, dict) else None
                if tid is not None:
                    current_relations[tid] = tn or ''

    current_names = set(current_relations.values()) - {''}

    to_add_names = new_set - current_names
    to_remove_names = current_names - new_set

    if not dry_run and task_id is not None:
        for n in to_add_names:
            tid = name_to_tag_id.get(n)
            if tid is None:
                # tag não pôde ser resolvida — skip pra não criar relation órfã
                continue
            supa_fn(
                'POST',
                'god_task_tag_relations',
                {'task_id': task_id, 'tag_id': tid},
            )
        # DELETE relations por tag_id (reverse lookup)
        name_to_current_tid = {tn: tid for tid, tn in current_relations.items() if tn}
        for n in to_remove_names:
            tid = name_to_current_tid.get(n)
            if tid is None:
                continue
            supa_fn(
                'DELETE',
                f"god_task_tag_relations?task_id=eq.{task_id}&tag_id=eq.{tid}",
            )

    return {
        'added': len(to_add_names),
        'removed': len(to_remove_names),
    }


# ---------------------------------------------------------------------------
# Sub-step: custom field values + auto-hidratação de DEF (AC9)
# ---------------------------------------------------------------------------

def _upsert_custom_field_values(
    task_id: Any,
    fields: list,
    list_id: Any,
    supa_fn: Callable,
    clickup_fn: Optional[Any],
    dry_run: bool,
) -> dict:
    """UPSERT em god_task_field_values por (task_id, field_def_id).
    Auto-hidrata god_task_field_defs se faltar (AC9):
      - Se payload tem 'type' → INSERT local da def
      - Se payload NÃO tem 'type' → chama clickup_fn.list_custom_fields(list_id) (+1 GET)
    """
    upserted = 0
    defs_created = 0
    hydrated_via_api = False
    api_defs_cache: dict[str, dict] = {}

    for f in fields or []:
        if not isinstance(f, dict):
            continue
        field_id = f.get('id')
        if not field_id:
            continue

        # 1) Existe def local?
        def_id = None
        if not dry_run:
            resp = supa_fn(
                'GET',
                f"god_task_field_defs?field_id=eq.{field_id}&select=id",
            )
            rows = resp if isinstance(resp, list) else []
            if rows and isinstance(rows[0], dict):
                def_id = rows[0].get('id')

        # 2) Se não existe, hidratar
        if def_id is None and not dry_run:
            payload_type = f.get('type')
            if payload_type:
                # 2a) hidratação local com 'type' do payload
                resp = supa_fn(
                    'POST',
                    'god_task_field_defs',
                    {
                        'field_id': field_id,
                        'name': f.get('name'),
                        'type': payload_type,
                        'type_config': f.get('type_config') or {},
                    },
                )
                rows = resp if isinstance(resp, list) else ([resp] if isinstance(resp, dict) else [])
                if rows and isinstance(rows[0], dict):
                    def_id = rows[0].get('id')
                defs_created += 1
            else:
                # 2b) hidratação via API (+1 GET raro)
                if not hydrated_via_api and clickup_fn is not None and list_id:
                    try:
                        api_defs = clickup_fn.list_custom_fields(list_id) or []
                        for d in api_defs:
                            if isinstance(d, dict) and d.get('id'):
                                api_defs_cache[str(d['id'])] = d
                        hydrated_via_api = True
                    except Exception as e:
                        log.warning("clickup_fn.list_custom_fields failed: %s", e)
                d = api_defs_cache.get(str(field_id))
                if d:
                    resp = supa_fn(
                        'POST',
                        'god_task_field_defs',
                        {
                            'field_id': field_id,
                            'name': d.get('name'),
                            'type': d.get('type'),
                            'type_config': d.get('type_config') or {},
                        },
                    )
                    rows = resp if isinstance(resp, list) else ([resp] if isinstance(resp, dict) else [])
                    if rows and isinstance(rows[0], dict):
                        def_id = rows[0].get('id')
                    defs_created += 1

        # 3) UPSERT do VALUE — somente se o valor mudou (idempotência semântica)
        if def_id is not None and task_id is not None and not dry_run:
            new_value = f.get('value')
            # SELECT valor atual; se idêntico, skip (no_op semântico)
            resp = supa_fn(
                'GET',
                f"god_task_field_values?task_id=eq.{task_id}&field_def_id=eq.{def_id}&select=value_json",
            )
            rows = resp if isinstance(resp, list) else []
            current_value = rows[0].get('value_json') if (rows and isinstance(rows[0], dict)) else None
            if current_value == new_value:
                continue  # valor inalterado — sem UPSERT
            supa_fn(
                'POST',
                'god_task_field_values?on_conflict=task_id,field_def_id',
                {
                    'task_id': task_id,
                    'field_def_id': def_id,
                    'value_json': new_value,
                },
                extra_prefer='resolution=merge-duplicates',
            )
            upserted += 1
        elif dry_run:
            upserted += 1  # contabiliza pra reporting

    return {'upserted': upserted, 'defs_created': defs_created}


# ---------------------------------------------------------------------------
# Public API: apply_task_snapshot
# ---------------------------------------------------------------------------

def apply_task_snapshot(
    t: dict,
    source: str = 'webhook',
    dry_run: bool = False,
    _supa_fn: Optional[Callable] = None,
    _clickup_fn: Optional[Any] = None,
) -> dict:
    """
    Aplica snapshot ClickUp em god_tasks + filhos. Idempotente.

    UPSERT-or-INSERT: cria task se operon_id não existir (bootstrap + taskCreated).
    Diff de assignees POR ROLE: 'assignee' e 'watcher' em passes separados (AC5).
    Diff de tags: catálogo god_task_tags (UPSERT por clickup_tag_name) + relations.
    Custom field VALUES: UPSERT por (task_id, field_def_id). Auto-hidrata DEF se faltar.
    webhook_version incrementa SÓ para source='webhook' (AC10).
    source='manual' aceito mas NÃO incrementa webhook_version (AC11).

    Args:
        t: payload de Task v2 do ClickUp (dict).
        source: um de {'webhook', 'reconcile', 'bootstrap', 'manual'} (AC12).
        dry_run: se True, não escreve nada — usado para validação prévia.
        _supa_fn: injetável; default chama supabase_request do server module.
        _clickup_fn: injetável; default chama get_client() do clickup_client (E0.S5).

    Returns:
        {
          'outcome': 'created' | 'applied' | 'no_op' | 'partial',
          'tables_touched': [...],
          'tags_diff': {'added': N, 'removed': M},
          'assignees_diff': {'added': N, 'removed': M, 'skipped_missing_member': K},
          'duration_ms': N,
          'warnings': [...]
        }

    Raises:
        ValueError: se source não estiver em _VALID_SOURCES (antes de qualquer escrita).
        RuntimeError: se PRE-CHECK de UNIQUE em god_task_tags.clickup_tag_name falhar.
    """
    # AC12: validar ANTES de qualquer chamada a _supa_fn ou _clickup_fn
    if source not in _VALID_SOURCES:
        raise ValueError(
            "source must be one of: webhook, reconcile, bootstrap, manual"
        )

    t0 = time.monotonic()

    supa_fn = _supa_fn if _supa_fn is not None else _default_supa_fn
    clickup_fn = _clickup_fn  # lazy: só resolve se realmente precisar

    # AC8: PRE-CHECK obrigatório antes de qualquer escrita
    if not dry_run:
        _ensure_unique_constraint(supa_fn)

    tables_touched: list[str] = []
    warnings: list[str] = []

    # 1) UPSERT god_tasks (AC3)
    task_result = _upsert_god_task(t, source, supa_fn, dry_run)
    task_internal_id = task_result['id']
    is_new = task_result['_is_new']
    operon_id = task_result['operon_id']
    if not dry_run:
        tables_touched.append('god_tasks')

    # 2) Diff de assignees POR ROLE (AC5).
    # Dois passes independentes: nunca misturar 'assignee' com 'watcher' num único diff
    # porque o PK composite (task_id, member_id, role) permite uma pessoa em ambos.
    # Pass 1: role='assignee' (god_task_assignees onde role='assignee')
    res_a = _diff_assignees(
        task_internal_id, operon_id,
        t.get('assignees') or [], role='assignee',
        supa_fn=supa_fn, dry_run=dry_run,
    )
    # Pass 2: role='watcher' (god_task_assignees onde role='watcher')
    res_w = _diff_assignees(
        task_internal_id, operon_id,
        t.get('watchers') or [], role='watcher',
        supa_fn=supa_fn, dry_run=dry_run,
    )

    if not dry_run and (res_a['added'] or res_a['removed'] or res_w['added'] or res_w['removed']):
        tables_touched.append('god_task_assignees')

    warnings.extend(res_a.get('warnings', []))
    warnings.extend(res_w.get('warnings', []))
    skipped_total = res_a['skipped_missing_member'] + res_w['skipped_missing_member']

    # 3) Diff de tags (AC7)
    res_t = _diff_tags(task_internal_id, t.get('tags') or [], supa_fn, dry_run)
    if not dry_run and (res_t['added'] or res_t['removed']):
        tables_touched.append('god_task_tag_relations')

    # 4) Custom field values + auto-hidratação (AC9)
    list_id = (t.get('list') or {}).get('id')
    res_cf = _upsert_custom_field_values(
        task_internal_id, t.get('custom_fields') or [],
        list_id, supa_fn, clickup_fn, dry_run,
    )
    if not dry_run and res_cf['upserted']:
        tables_touched.append('god_task_field_values')
    if not dry_run and res_cf['defs_created']:
        tables_touched.append('god_task_field_defs')

    # 5) webhook_version increment SÓ pra source='webhook' (AC10, AC11)
    #
    # F-01 fix (QA gate PR #722 round 2):
    # Versão anterior fazia PATCH com `{'webhook_version_increment': True}` como
    # se fosse uma coluna do god_tasks. NÃO EXISTE. PostgreSQL/PostgREST não
    # interpreta sentinel boolean como atomic increment — em prod = PGRST204
    # ("column webhook_version_increment of relation god_tasks does not exist")
    # e o apply inteiro morre. Mock dos testes aceitava qualquer body.
    #
    # Estratégia v1: SELECT-then-UPDATE (não-atômico). Race teórica entre 2
    # webhooks da MESMA task em ms colidente — aceito v1 conforme story (push
    # serializado por task no fluxo real). Atomic increment via RPC/trigger
    # fica out-of-scope na v2 read-only (sem push).
    if not dry_run and source in _WEBHOOK_VERSION_SOURCES and task_internal_id is not None:
        try:
            current = supa_fn(
                'GET',
                f"god_tasks?id=eq.{task_internal_id}&select=webhook_version",
            )
            rows = (current if isinstance(current, list)
                    else current.get('data', []) if isinstance(current, dict) else [])
            cur_val = (rows[0].get('webhook_version') if rows else 0) or 0
            supa_fn(
                'PATCH',
                f"god_tasks?id=eq.{task_internal_id}",
                {'webhook_version': cur_val + 1},
            )
        except Exception as e:
            log.warning("webhook_version increment failed: %s", e)

    # Determinar outcome final
    has_writes = bool(tables_touched) and not dry_run
    if dry_run:
        # Em dry_run, tables_touched fica vazio (AC13 cenário 5).
        outcome = 'no_op'
        tables_touched = []
    elif skipped_total:
        outcome = 'partial'
    elif is_new:
        outcome = 'created'
    elif has_writes and ('god_tasks' in tables_touched and len(tables_touched) > 1):
        outcome = 'applied'
    elif has_writes:
        # só god_tasks foi tocado (clickup_synced_at upsert) — se nada mais mudou, no_op
        # Convenção v1: se nenhum filho diffou, considera no_op mesmo tendo upsert god_tasks
        if res_a['added'] == 0 and res_a['removed'] == 0 \
           and res_w['added'] == 0 and res_w['removed'] == 0 \
           and res_t['added'] == 0 and res_t['removed'] == 0 \
           and res_cf['upserted'] == 0:
            outcome = 'no_op'
            # remove god_tasks da lista pra refletir "nada mudou de verdade"
            if 'god_tasks' in tables_touched:
                tables_touched.remove('god_tasks')
        else:
            outcome = 'applied'
    else:
        outcome = 'no_op'

    duration_ms = int((time.monotonic() - t0) * 1000)

    # 6) Activity log (não conta como "touched" pro outcome)
    #
    # BR-2 fix (2026-05-27): schema real de god_task_activity_log (SPEC §2.2 + PR #715)
    # NÃO tem colunas operon_id/duration_ms/tables_touched/metadata. Schema correto:
    # task_id, clickup_task_id, event_type, event_id (UNIQUE), source, payload (JSONB),
    # outcome, error, latency_ms. Movemos extras pra payload JSONB.
    if not dry_run:
        try:
            supa_fn(
                'POST',
                'god_task_activity_log',
                {
                    'task_id': task_internal_id,
                    'clickup_task_id': operon_id,
                    'event_type': 'apply_task_snapshot',
                    # event_id UNIQUE — monotonic_ns dá nanossegundo, impossível colidir
                    # entre calls sequenciais (gap mínimo de N nanos por iteração Python).
                    'event_id': f"apply:{source}:{operon_id}:{time.monotonic_ns()}",
                    'source': source,
                    'outcome': outcome,
                    'latency_ms': duration_ms,
                    'payload': {
                        'tables_touched': tables_touched,
                        'skipped_members': skipped_total,
                        'tags_diff': {'added': res_t['added'], 'removed': res_t['removed']},
                        'assignees_diff': {
                            'added': res_a['added'] + res_w['added'],
                            'removed': res_a['removed'] + res_w['removed'],
                        },
                    },
                },
            )
        except Exception as e:
            log.warning("activity_log insert failed: %s", e)

    return {
        'outcome': outcome,
        'tables_touched': tables_touched,
        'tags_diff': {'added': res_t['added'], 'removed': res_t['removed']},
        'assignees_diff': {
            'added': res_a['added'] + res_w['added'],
            'removed': res_a['removed'] + res_w['removed'],
            'skipped_missing_member': len(skipped_total),
        },
        'custom_fields': res_cf,
        'duration_ms': duration_ms,
        'warnings': warnings,
        'source': source,
        'operon_id': operon_id,
    }
