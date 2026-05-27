# Épico E2 — Anexos + checklist + time + views + estrutura

- **ID:** EPIC-CLICKUP-MIRROR-E2-2026-05-26
- **Data:** 2026-05-26
- **Autor:** Bob (Strategist) / aiox-pm
- **Status:** Pronto para `@sm *create-next-story` (após E1 completo)
- **Dependências:** **E1 obrigatório** (pipeline HMAC + dedupe + activity_log + EventHandler base)
- **Companion docs:**
  - PRD §5.4 (RF-35, RF-36, RF-37), §5.8 (RF-73) — `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
  - SPEC §3.3, §7 (anexos), §1 (worker) — `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
  - Gate PO v2 §findings I-14, I-17 — `docs/gates/PO-GATE-CLICKUP-MIRROR-V2-2026-05-26.md`
- **Iniciativa:** ClickUp → Spalla Mirror 100% (One-Way Passive)

---

## 1. Resumo executivo

Completar a cobertura de eventos webhook com os 4 grupos que ficaram em E1: **anexos** (com download pro Supabase Storage), **checklist** (6 eventos), **time tracking** (já implementado em E1 pra `taskTimeTrackedUpdated`, aqui formaliza) e **estrutura** (3 grupos × 3 eventos = 9 — spaces, folders, lists). Além disso, popular `god_views` via bootstrap delta no `register-webhook` (não há evento "viewCreated" no ClickUp, então confiar em reconcile semanal para captura de novas views).

Também adicionar o **worker `clickup-attachment-worker`** (cron 1min) que processa `god_task_attachments WHERE download_status='pending'` — download paralelo, 10 conexões máx, timeout 30s/anexo, marca `too_large` se >100MB.

Depois deste épico, **tudo** do ClickUp aparece no Spalla via webhook: comment, anexo, checklist marcado, time entry, list/folder/space novos. Falta só reconciler (E3) como fallback e frontend (E5) pra renderizar.

## 2. Escopo

### IN
- **Attachment events:** handler `taskAttachmentPosted` → INSERT em `god_task_attachments` (status `pending`) + download síncrono se ≤5MB, senão deixa pro worker
- **Worker `/api/cron/clickup-attachment-worker`** (1min, 10 paralelos, timeout 30s, max 100MB) — RF-29 formalizada (I-17)
- **Checklist events** (6): `taskChecklistCreated`, `taskChecklistUpdated`, `taskChecklistDeleted`, `taskChecklistItemCreated`, `taskChecklistItemUpdated`, `taskChecklistItemDeleted` — popula `god_task_checklist`
- **Structure events** (9):
  - `listCreated`, `listUpdated`, `listDeleted` → `god_lists`
  - `folderCreated`, `folderUpdated`, `folderDeleted` → `god_folders`
  - `spaceCreated`, `spaceUpdated`, `spaceDeleted` → `god_spaces`
- Supabase Storage bucket `spalla-clickup-attachments` criado + RLS + signed URL flow
- Endpoint `GET /api/attachments/{id}/url?ttl=3600` — gera signed URL temporária
- MIME allowlist permissivo (deny `.exe/.sh/.bat`) + size validation

### OUT
- Views via webhook — **não há evento ClickUp para "viewCreated/Updated/Deleted"**. Espelho de `god_views` é feito por: (a) bootstrap em E0, (b) reconcile semanal full mode em E3, (c) endpoint admin `force-resync-structure` (incluído aqui pra trigger manual)
- Render visual de views (out-of-scope v1)
- Frontend (E5)
- Custom field DEFINITION webhook (`taskCustomFieldUpdated` já cobre em E1; full mode semanal em E3)

## 3. Pré-requisitos

- **E1 completo** (pipeline base + handlers task/comment)
- Acesso admin ao Supabase Storage do projeto Case para criar bucket
- `SUPABASE_STORAGE_BUCKET=spalla-clickup-attachments` em env
- `ATTACHMENT_MAX_SYNC_MB=5` e `ATTACHMENT_MAX_TOTAL_MB=100` em env
- Capacidade de download do Railway (banda + disco temp pra arquivos até 100MB)
- Fixture real de cada um dos 16 eventos novos (10 estrutura + 6 checklist + revalidação attachment)

## 4. Requisitos funcionais cobertos

**Do PRD v2:**
- RF-35 (`taskAttachmentPosted` + download Storage)
- RF-36 (6 eventos checklist)
- RF-37 (9 eventos estrutura)
- RNF-4 (anexo síncrono ≤5MB, async senão)
- RNF-10 (Storage bucket dedicado + signed URL TTL 1h)
- **RF-29 (novo, formalização I-17):** Cron `clickup-attachment-worker` 1min, 10 paralelos, timeout 30s/anexo, marca `too_large` se >100MB

**Não cobertos aqui:**
- RF-50..56 (reconciler — E3)
- RF-70..76 (frontend — E5)

## 5. Critérios de aceite

### Do PRD §10 cobertos
- **AC-2** — Anexo no ClickUp → baixa pro Storage Spalla + linha em `god_task_attachments` com `storage_path` ≤30s. Thumb fica em E5.
- **AC-3** (parcial) — Crio task no ClickUp → aparece em list/folder/space corretos (já em E1; aqui só completa com `listCreated` resolvendo nova list automaticamente).
- **AC-8** — List/Folder/Space novo no ClickUp aparece em `god_lists`/`god_folders`/`god_spaces` ≤5s. Sidebar fica em E5.
- **AC-11** (parcial) — `/views` lista views espelhadas. Bootstrap (E0) + reconcile semanal (E3) populam; aqui adiciona endpoint admin `force-resync-views/{parent_type}/{parent_id}` pra refresh manual.

### Específicos do épico
- **AC-E2.1** — Anexo ≤5MB: webhook chega → handler baixa síncrono → `download_status='downloaded'` + `storage_path` populado ≤15s total.
- **AC-E2.2** — Anexo >5MB e ≤100MB: webhook chega → row `download_status='pending'` → worker processa em ≤2min → `download_status='downloaded'`.
- **AC-E2.3** — Anexo >100MB: row `download_status='too_large'` + `clickup_url` preservado pra fallback (frontend mostra link CDN ClickUp).
- **AC-E2.4** — Signed URL gerada via `GET /api/attachments/{id}/url` expira em 1h e funciona com header Authorization do Spalla.
- **AC-E2.5** — 6 eventos checklist cobertos com fixture real cada (criar checklist, marcar item, atualizar título, deletar item, etc.).
- **AC-E2.6** — 9 eventos estrutura cobertos: criar list nova no ClickUp → `god_lists` ≤5s + log JSON.
- **AC-E2.7** — Worker processa 10 anexos em paralelo sem race condition (testado com fixture de 50 anexos pending).
- **AC-E2.8** — RLS no bucket Storage: client anon não acessa storage_path; service_role acessa.

## 6. Stories sugeridas (6 stories)

| # | Título | Objetivo de 1 linha |
|---|--------|----------------------|
| E2.S1 | Bucket Storage spalla-clickup-attachments + RLS + signed URL endpoint | Criar bucket, policies, `GET /api/attachments/{id}/url` |
| E2.S2 | Handler taskAttachmentPosted + download síncrono ≤5MB | Insert pending → if size<=5MB download inline, senão deixa pending |
| E2.S3 | Worker clickup-attachment-worker (cron 1min, 10 paralelos) | Processa pending, marca too_large se >100MB, retry exponencial em fail |
| E2.S4 | 6 handlers checklist | `checklist_created`, `_updated`, `_deleted`, `_item_created`, `_item_updated`, `_item_deleted` |
| E2.S5 | 9 handlers estrutura (space/folder/list × create/update/delete) | Espelha `god_spaces`/`god_folders`/`god_lists` automático |
| E2.S6 | Endpoint admin force-resync-structure + force-resync-views | Trigger manual pra recapturar estrutura/views (cobre o gap de "não há evento viewCreated") |

## 7. Definition of Done do épico

- [ ] 16 eventos novos cobertos (1 attachment + 6 checklist + 9 estrutura) com fixture real
- [ ] Worker rodando em prod com `apscheduler`, métricas em log JSON
- [ ] Bucket Storage criado, RLS testado (anon vs service)
- [ ] 5 anexos reais baixados em dogfood: 1 pequeno (síncrono), 1 médio (worker), 1 grande (too_large), 1 PDF, 1 imagem
- [ ] Signed URL gerada e validada via `curl -I` → 200 + content-type correto
- [ ] List/Folder/Space novos criados no ClickUp Allin durante teste → aparecem ≤5s
- [ ] Checklist criado no ClickUp + item marcado → `god_task_checklist.completed=true` ≤5s
- [ ] Latência total medida: anexo ≤5MB webhook → Storage URL acessível ≤15s p95
- [ ] Rollback procedure documentado (§9)
- [ ] I-14 endereçado: durante dogfood de E0, coletar 1 sample por tipo de view (board/calendar/gantt/etc) e anexar em `docs/legacy/` ou comentário SQL (continuação do plano de I-14)

## 8. Riscos específicos

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| Download de anexo grande trava Railway (memória/disco) | Média | Alto | Streaming download (chunks 64KB) + cleanup temp file no finally |
| MIME spoofing (`.exe` renomeado pra `.pdf`) | Baixa | Médio | MIME detection via header `Content-Type` do ClickUp + magic bytes check no worker |
| Worker concorrente puxa mesma row pending 2× | Média | Médio | `SELECT ... FOR UPDATE SKIP LOCKED` na query de pickup |
| Bucket Storage atinge limite de plano Supabase | Baixa | Médio | Alert quando bucket >80%; lifecycle pra arquivos antigos (>1 ano) → mover pra cold storage |
| `folderCreated` chega ANTES de `spaceCreated` pai (out-of-order) | Média | Médio | FK violation → handler captura e busca `space` via API `clickup.get_folder` antes de inserir; idempotente |
| `taskAttachmentPosted` mas task ainda não existe em `god_tasks` | Baixa | Médio | Handler resolve task: se não existe, busca via `clickup.get_task` → `apply_task_snapshot` antes de inserir anexo |
| Signed URL TTL 1h expira mid-session pro operador | Baixa | Baixo | Frontend (E5) renova URL antes de expirar; pra esta fase, TTL 1h é suficiente |
| Não existe evento "viewCreated" no ClickUp | Confirmado | Médio | Bootstrap E0 + reconcile full semanal E3 + endpoint manual `force-resync-views` aqui cobrem |

## 9. Rollback procedure

**Se worker de anexo quebrar (downloads falhando em massa):**
1. Desativar cron: `apscheduler.remove_job('clickup-attachment-worker')`.
2. `UPDATE god_task_attachments SET download_status='pending'` (deixar como pending, frontend fallback pra `clickup_url` CDN).
3. Investigar logs; reativar após fix.

**Se bucket Storage corromper ou esgotar plano:**
1. Mudar `download_status` de todos pra `failed` temporariamente.
2. Frontend (E5) tem fallback pra `clickup_url` (CDN ClickUp, requer login no ClickUp pra acessar).
3. Migrar pra bucket novo + atualizar `storage_path` em massa via `UPDATE`.

**Se handler de estrutura quebrar:**
1. Mesmo padrão de E1: feature flag `CLICKUP_STRUCTURE_HANDLERS_ENABLED=false` → handlers respondem mas não escrevem.
2. Reconciler (E3) pode reconstituir estrutura via `clickup.list_spaces()` → atrasa propagação mas não perde dado.

**Se RLS do bucket estiver mal configurado:**
1. Restringir bucket pra `private` total no Supabase dashboard.
2. Signed URL flow continua funcional via service_role no backend.

**Sinal de "rollback necessário":**
- Worker fila cresce sem reduzir (>1000 pending por >1h) → para worker + investigar
- Erros >20% nos handlers de estrutura → flag off
- Custo Storage subindo >2× projetado → revisar lifecycle

## 10. Issues do gate PO v2 endereçados

- **I-14** (LOW) — `god_views.config JSONB` sem schema: durante dogfood deste épico (quando testar `force-resync-views`), coletar 1 sample por tipo e documentar em commento SQL.
- **I-17** (LOW) — Worker de anexo sem RF formal: este épico **cria RF-29** ("Cron `clickup-attachment-worker` rodando 1min, 10 paralelos, timeout 30s/anexo, marca `too_large` se >100MB"). Story E2.S3 implementa.

## 11. Estimativa

| Cenário | Dias úteis |
|---------|------------|
| Low (downloads simples, eventos checklist diretos) | **3** |
| Likely (1 round de ajuste em worker concorrência, fixture estrutura precisa captura manual) | **4** |
| High (Storage RLS quebra, MIME detection precisa lib nova, worker race condition) | **5** |

Risk-adjusted Pax: 4-5d ⚠.

## 12. Sequenciamento

```
E2.S1 (bucket + signed URL) ─────┐
                                  │
E2.S2 (handler attachment) ──────┼──> E2.S3 (worker async)
                                  │
E2.S4 (6 checklist handlers) ────┤
                                  │
E2.S5 (9 estrutura handlers) ────┼──> E2.S6 (force-resync admin)
                                  │
```

**Paralelizável:** S1 (infra Storage) independente. S2+S3 (anexo + worker) em sequência mas mesmo dev. S4+S5 paralelos. S6 último (depende de estrutura existir).

---

**Próximo passo após E1 completo:** `@sm *create-next-story` no E2.S1.
