---
title: Handoff — Frontend ClickUp Mirror Explorer (página "ClickUp")
type: handoff
status: in-progress
date: 2026-05-29
branch: feat/clickup-mirror-frontend-explorer
---

# Handoff: construir a página "ClickUp" no frontend do Spalla

Retomar numa sessão LIMPA (`/clear`) — a sessão anterior saturou o contexto e as
ferramentas de leitura começaram a estourar (risco de editar arquivo grande às cegas).

## Objetivo (Kaique, dono)
> "esse espelho das tarefas deveria mostrar lá no Spalla também, mirror de tudo com a
> estrutura que já tem no clickup e dos folders etc. Essas views precisam estar
> sincronizadas no front-end."

Página NOVA "ClickUp" (não mexer na page `tasks` legacy nem command-center). Escopo:
navegador Spaces→Folders→Lists + tabela de tasks + detalhe da task (subtasks,
checklists, comentários, deps, anexos) + render das views.

## JÁ FEITO (backend, mergeado em main via #773+#774)
- 4 endpoints JWT-gated, backend `http.server` em `app/backend/14-APP-server.py`:
  - `GET /api/clickup/mirror/tree` → `{spaces:[{id,name,folders:[{id,name,task_count,lists:[{id,name,task_count}]}],folderless_lists:[...]}], counts}`
  - `GET /api/clickup/mirror/tasks?list_id=&page=&page_size=&include_archived=&top_level_only=` → `{list_id,page,count,tasks:[{clickup_task_id,name,status,priority,due_date_ms,start_date_ms,date_updated_ms,assignees:[{username,profile_picture,...}],tags:[name]}]}`
  - `GET /api/clickup/mirror/task/{id}` → task completa + `{subtasks,checklists:[{name,items:[{name,resolved}]}],comments:[{comment_text,author,date_ms}],dependencies:[{depends_on_task_id,dependency_type}],linked_tasks,attachments}`
  - `GET /api/clickup/mirror/views?parent_type=space|folder|list&parent_id=` → `{count,views:[{clickup_view_id,name,type,visibility,protected}]}`
- Read layer: `app/backend/clickup_mirror_read.py` (5 testes verdes). Dockerfile COPY OK.
- `status` e `priority` nas tasks são OBJETOS jsonb do ClickUp: `status={status,color,...}`, `priority={priority,color,id}` (ou null). No frontend usar `t.status?.status` e `t.priority?.priority`.
- Dados reais: 4 spaces, 16 folders, 118 lists, 702 tasks, 227 views. List exemplo com tasks: `901113651795` (customer-success, 129 top-level).

## JÁ FEITO (frontend, nesta branch — NÃO commitado ainda)
- `app/frontend/10-APP-index.html`: nav item "ClickUp" adicionado após o item "Tarefas"
  (linha ~448), com `@click="navigate('clickup'); loadClickupTree()"`. **Já aplicado.**

## FALTA FAZER (frontend)
### 1. Markup da página em `10-APP-index.html`
Adicionar uma `<section x-show="ui.page === 'clickup'">` (achar onde as outras páginas
`x-show="ui.page === 'X'"` ficam — buscar `x-show="ui.page === 'tasks'"` e inserir uma
section irmã). Layout 3 colunas (reusar classes `op-*` existentes):
- Coluna esquerda: árvore. `<template x-for="sp in clickup.tree.spaces">` → folders →
  lists. Cada list clicável: `@click="openClickupList(l.id, l.name)"`. Mostrar task_count.
- Coluna central: header com nome da list + tabela `<template x-for="t in clickup.tasks">`
  colunas nome / status (`t.status?.status`) / assignees (avatares `igPhoto`/profile_picture)
  / tags / due date (fmt de due_date_ms). Linha clicável → `openClickupTask(t.clickup_task_id)`.
  Botão "Views" → `loadClickupViews('list', clickup.selectedList.id)`.
- Coluna/painel direita OU modal: detalhe da task (`clickup.selectedTask`): descrição,
  subtasks, checklists (com items resolved), comentários, deps, anexos.
- Aba/seção de views: `<template x-for="v in clickup.views">` com nome + type (badge).
- Estados de loading (`clickup.loading`) e vazio.

### 2. Estado + métodos em `11-APP-app.js` (dentro do return de operon())
Achar um ponto seguro de inserção (ex: logo antes de `navigate(page) {` na ~7276, ou
junto de outros métodos `loadX`). Adicionar:
```js
// estado (adicionar no objeto de dados/ui inicial):
clickup: { tree:{spaces:[]}, counts:{}, selectedList:null, tasks:[], selectedTask:null, views:[], loading:false, error:'' },

// helper de fetch autenticado (padrão do app):
async _clickupFetch(path) {
  const token = localStorage.getItem('spalla_access_token');
  const r = await fetch(`${CONFIG.API_BASE}${path}`, { headers: { 'Authorization': `Bearer ${token}` } });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
},
async loadClickupTree() {
  this.clickup.loading = true; this.clickup.error='';
  try { const d = await this._clickupFetch('/api/clickup/mirror/tree'); this.clickup.tree = d; this.clickup.counts = d.counts; }
  catch(e){ this.clickup.error = String(e); } finally { this.clickup.loading=false; }
},
async openClickupList(listId, listName) {
  this.clickup.selectedList = { id: listId, name: listName };
  this.clickup.selectedTask = null; this.clickup.views = [];
  this.clickup.loading = true;
  try { const d = await this._clickupFetch(`/api/clickup/mirror/tasks?list_id=${encodeURIComponent(listId)}&page_size=200`); this.clickup.tasks = d.tasks || []; }
  catch(e){ this.clickup.error=String(e); } finally { this.clickup.loading=false; }
},
async openClickupTask(taskId) {
  this.clickup.loading = true;
  try { this.clickup.selectedTask = await this._clickupFetch(`/api/clickup/mirror/task/${encodeURIComponent(taskId)}`); }
  catch(e){ this.clickup.error=String(e); } finally { this.clickup.loading=false; }
},
async loadClickupViews(parentType, parentId) {
  try { const d = await this._clickupFetch(`/api/clickup/mirror/views?parent_type=${parentType}&parent_id=${encodeURIComponent(parentId)}`); this.clickup.views = d.views || []; }
  catch(e){ this.clickup.error=String(e); }
},
```
ATENÇÃO: o arquivo tem `_pageToRoute(page)` com `const map = {}` (linha ~8057) que
retorna `map[page]||page` → rota `/clickup` já funciona, não precisa mexer.
`navigate()` (linha ~7276) seta `this.ui.page=page` — não precisa de hook extra porque
o `@click` da nav já chama `loadClickupTree()`. (Opcional: adicionar
`if(page==='clickup' && !this.clickup.tree.spaces.length) this.loadClickupTree()`.)

### 3. Cache-bust
Em `10-APP-index.html`, bump o `?v=` do `<script src="11-APP-app.js?v=278">` → v279.

### 4. Testar local + PR
- Subir backend local (precisa SUPABASE_URL/SERVICE_KEY + CLICKUP_* no env) e abrir a UI,
  OU testar os endpoints com curl + um JWT/API key (API key integration
  `clickup-mirror-e1-e3` em `~/Downloads/comandos-pra-rodar/20260529-194248-*.txt`).
- Commit + push na branch `feat/clickup-mirror-frontend-explorer` (PR #774 já existe; ou
  novo PR se preferir separar o frontend).

## Padrões do codebase (confirmados)
- Frontend = Alpine.js inline em `10-APP-index.html` (~13454 linhas). Páginas via
  `x-show="ui.page === 'X'"`. x-data raiz = `operon()` em `11-APP-app.js`.
- Fetch autenticado: `fetch(CONFIG.API_BASE + path, {headers:{Authorization:'Bearer '+localStorage.getItem('spalla_access_token')}})`.
- `igPhoto(nome)` existe pra avatar. `marked` disponível pra markdown (descrição da task).
- O arquivo `11-APP-app.js` tem MUITAS linhas em branco (8060-10000+ vazias) — cuidado ao
  ler regiões grandes (estoura contexto). Editar por âncora de string única.
