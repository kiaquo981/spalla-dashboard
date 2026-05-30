---
title: FIX — rotas /api/clickup/mirror/* faltando no do_GET (causa do 404 / "Failed to fetch")
type: handoff
status: fix-applied-needs-commit
date: 2026-05-30
---

# Root cause do "Failed to fetch" na página ClickUp

**NÃO era deploy pendente.** Era BUG de código no `main`.

O `do_GET` em `app/backend/14-APP-server.py` tinha a rota `webhook-health` mas
**as 4 rotas `/api/clickup/mirror/*` nunca foram adicionadas ao dispatch** — elas
se perderam na resolução do conflito de merge do 14-APP-server.py (commit 11ecc05 /
c9e3742). Os HANDLERS existem (`_handle_clickup_mirror_tree` etc, ~linha 3223), mas
nada os chamava → requests caíam no fallback de arquivo estático → **404 "File not found"**.

Prova: `webhook-health`=200, `mirror/tree`=404, `bootstrap-status`=404 também
(404 "File not found" = handler estático, não JSON do app).

## FIX (já aplicado na working tree, branch main, ~linha 4319)

Após o `elif self.path == '/api/clickup/admin/webhook-health':` block, adicionado:
```python
        elif self.path == '/api/clickup/mirror/tree':
            self._handle_clickup_mirror_tree()
        elif self.path.startswith('/api/clickup/mirror/tasks'):
            self._handle_clickup_mirror_tasks()
        elif self.path.startswith('/api/clickup/mirror/views'):
            self._handle_clickup_mirror_views()
        elif re.match(r'^/api/clickup/mirror/task/([^?]+)', self.path):
            _m = re.match(r'^/api/clickup/mirror/task/([^?]+)', self.path)
            self._handle_clickup_mirror_task_detail(_m.group(1))
```

## FALTA (shell saturou — fazer em sessão limpa)
1. `python3 -m py_compile app/backend/14-APP-server.py` (confirmar compila)
2. branch + commit + push + PR (ou commit direto se permitido)
3. Deploy Railway backend (conta empresa/outlook — Zion não tem acesso CLI)
4. Validar: `curl .../api/clickup/mirror/tree -H "X-API-Key: <key>"` → 200 JSON
5. Recarregar página ClickUp no Spalla → árvore carrega

## Nota: do_POST já tem as rotas mirror? NÃO — mirror é só GET, OK.
Verificar que NÃO há rota mirror duplicada.
