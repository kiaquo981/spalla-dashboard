# Épico E4 — Legacy (Decision Record + Verification)

- **ID:** EPIC-CLICKUP-MIRROR-E4-2026-05-26
- **Data:** 2026-05-26
- **Autor:** Bob (Strategist) / aiox-pm
- **Status:** **EXECUTADO (parcialmente)** — verificação automatizada pendente; pronto para `@sm *create-next-story` na story de verificação
- **Dependências:** **Independente** (já foi executado antes da abertura formal deste épico — pode rodar verificação a qualquer momento, paralelo aos outros)
- **Companion docs:**
  - PRD §5.7 (RF-60..65), §10 (AC-12) — `docs/PRD-CLICKUP-MIRROR-100-2026-05-26.md`
  - SPEC §8.3, §13 — `docs/SPEC-CLICKUP-MIRROR-100-2026-05-26.md`
  - `docs/legacy/create-milestone-pause.md` — doc canônica da decisão
  - Issue `case-company/spalla-dashboard#713` — issue legado no upstream
  - Gate PO v2 §findings I-16 — `docs/gates/PO-GATE-CLICKUP-MIRROR-V2-2026-05-26.md`
- **Iniciativa:** ClickUp → Spalla Mirror 100% (One-Way Passive)

---

## 1. Resumo executivo

Este épico é **especial**: a maior parte da Fase 4 do PRD já foi executada durante a sessão de planejamento (decisão Kaique 2026-05-26 de remover push). O que resta é **registrar formalmente** o que foi feito + **adicionar verificação automatizada** que garante a decisão não regrida (teste de regressão obrigatório, conforme I-16 do gate PO v2).

**O que JÁ FOI feito (antes deste épico):**
1. Decisão registrada em PRD §5.7 e SPEC §8.3
2. `docs/legacy/create-milestone-pause.md` criada com decisão, motivo, reativação
3. Issue `case-company/spalla-dashboard#713` aberta no upstream com label `legacy`

**O que ESTE ÉPICO entrega:**
1. Garantir que `LEGACY_CREATE_MILESTONE=false` é o default em produção (auditar env Railway)
2. Garantir que `CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED=false` é default em produção
3. Garantir que `_handle_clickup_push` está fora do roteador (apenas função preservada `@deprecated`)
4. **Adicionar teste automatizado de regressão (AC-12 + I-16):** `LEGACY_CREATE_MILESTONE=false` → POST `/api/clickup/create-milestone` → 410 + header `X-Spalla-Hint`
5. Linkar issue #713 ao PRD/SPEC formalmente

## 2. Escopo

### IN
- **Verificação 1 (env audit):** Confirmar que Railway/Vercel/Docker env tem `LEGACY_CREATE_MILESTONE=false` e `CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED=false` como default. Se não tiver, adicionar.
- **Verificação 2 (router audit):** Grep em `14-APP-server.py` confirmando que `_handle_clickup_push` não está no `path_routing` dict / `if request.path.startswith('/api/clickup/push')`.
- **Verificação 3 (endpoint behavior):** `curl POST` em `/api/clickup/create-milestone` retorna 410 com header `X-Spalla-Hint`.
- **Verificação 4 (cron behavior):** `curl POST` em `/api/cron/sync-calendar-to-clickup` retorna 503 ou no-op (decidir comportamento se rota ainda existe).
- **Adicionar teste automatizado** em suite Python (pytest ou unittest):
  - `test_create_milestone_returns_410_when_flag_false()` — flag default → POST → assert 410 + header
  - `test_create_milestone_works_when_flag_true()` — flag=true → POST → assert 200 (sanity check pra reativação futura)
  - `test_clickup_push_route_returns_404()` — POST `/api/clickup/push/<uuid>` → 404 (rota removida do dispatch)
- **Linkar issue #713** ao PRD §5.7 e SPEC §8.3 via referência no commit message + adicionar URL no PRD (não modificar PRD agora — vira tarefa do PO se necessário)

### OUT
- Deletar código de `_handle_create_clickup_milestone` ou `_handle_clickup_push` — preservar conforme decisão (Gobbi pode reativar)
- Mudar comportamento da flag (default permanece false)
- Modificar PRD/SPEC originais — apenas referenciar
- Implementar UX no frontend pra mostrar "endpoint legado" (não escopo)

## 3. Pré-requisitos

- Acesso ao Railway/Vercel pra auditar env
- `gh` CLI configurado com acesso ao upstream `case-company/spalla-dashboard`
- Suite de testes Python já existindo no repo (ou criar uma mínima se não existe — verificar com `find . -name "test_*.py" -path "*backend*"`)
- Acesso a env de staging pra teste de flag=true (sanity check)

## 4. Requisitos funcionais cobertos

**Do PRD v2:**
- RF-60 (não implementar push) — **já vigente por escopo dos outros épicos**
- RF-61 (endpoint legacy 410 com hint header) — **já implementado**; aqui verifica + testa
- RF-62 (cron Calendar desabilitado por env) — **já implementado**; aqui verifica + testa
- RF-63 (push endpoint removido do roteador) — **já implementado**; aqui verifica + testa
- RF-64 (doc `docs/legacy/create-milestone-pause.md`) — **JÁ CRIADA**
- RF-65 (issue GitHub upstream) — **JÁ ABERTA** (#713)

## 5. Critérios de aceite

### Do PRD §10 cobertos
- **AC-12** — Endpoint legacy `/api/clickup/create-milestone` com `LEGACY_CREATE_MILESTONE=false` (default) retorna `410 Gone` + header `X-Spalla-Hint: set LEGACY_CREATE_MILESTONE=true to re-enable. See docs/legacy/create-milestone-pause.md`. **+ teste automatizado** garantindo regressão zero (I-16).

### Específicos do épico
- **AC-E4.1** — Audit Railway env: `LEGACY_CREATE_MILESTONE` ausente OU `=false`. Se ausente, adicionar explícito como `false`.
- **AC-E4.2** — Audit Railway env: `CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED` ausente OU `=false`.
- **AC-E4.3** — Grep `14-APP-server.py`: nenhuma referência ativa a `/api/clickup/push/` no dispatch. Função `_handle_clickup_push` preservada como `@deprecated` ou comentário.
- **AC-E4.4** — `curl -i -X POST https://<spalla-host>/api/clickup/create-milestone` retorna `HTTP/1.1 410 Gone` + header `X-Spalla-Hint` populado.
- **AC-E4.5** — Suite de testes Python contém 3 testes (410 default, 200 reativado, 404 push removed) — **todos passando** em CI/local.
- **AC-E4.6** — `docs/legacy/create-milestone-pause.md` referenciada nos commits + acessível em prod (deploy posterior tem ela disponível).
- **AC-E4.7** — Issue #713 aberta, label `legacy` aplicada, body cita PRD/SPEC v2 — confirmado via `gh issue view 713`.

## 6. Stories sugeridas (3 stories)

| # | Título | Objetivo de 1 linha |
|---|--------|----------------------|
| E4.S1 | Audit env + router + endpoint behavior em prod | Verificar AC-E4.1..AC-E4.4 manualmente + documentar findings |
| E4.S2 | Adicionar testes automatizados de regressão (I-16) | 3 testes pytest cobrindo AC-12 + AC-E4.5; integrar em CI se existir |
| E4.S3 | Verificar/atualizar referências cruzadas (issue #713, PRD §5.7, SPEC §8.3) | Garantir que doc legacy → PRD → SPEC → issue formam cadeia rastreável |

## 7. Definition of Done do épico

- [ ] AC-E4.1..AC-E4.7 todos OK em audit manual
- [ ] 3 testes automatizados criados, todos passando
- [ ] Se CI não existir no repo Spalla: nota em `docs/legacy/create-milestone-pause.md` apontando "rodar `pytest tests/test_legacy_endpoints.py` antes de deploy" + adicionar comando no `package.json` ou `Makefile` se existir
- [ ] Findings do audit registrados num comment na issue #713 (estado atual da decisão)
- [ ] Decisão final formalizada: nada mais a fazer em E4; reativação fica pra futuro quando/se Gobbi pedir

## 8. Riscos específicos

| Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|
| Env var ausente em Railway → default Python pode ser `True` em vez de `False` | Média | Alto | Adicionar `LEGACY_CREATE_MILESTONE=false` explícito em Railway; código já tem fallback `os.environ.get('LEGACY_CREATE_MILESTONE', 'false').lower() == 'true'` (verificar) |
| Suite de testes não existe → criar do zero pra 3 testes | Média | Baixo | Criar `tests/test_legacy_endpoints.py` mínimo com fixtures Mock; usar `unittest` se pytest não disponível |
| Dev futuro reativa `_handle_clickup_push` no roteador sem revisar PRD | Média | Médio | Teste automatizado E4.S2 quebra na próxima CI run → pega regressão |
| Issue #713 fica desatualizada após mudanças | Baixa | Baixo | E4.S3 comenta findings; se Kaique quiser fechar issue depois, ok |
| `docs/legacy/` não é deploy pra prod (só repo) | Baixa | Baixo | Por design — é doc de dev. URL no header `X-Spalla-Hint` aponta pro repo público |

## 9. Rollback procedure

**Este épico é majoritariamente documentação + testes. Rollback raro.**

**Se algum teste novo quebrar build legítimo:**
1. Marcar teste como `@pytest.mark.skip(reason="rollback in progress")` temporariamente.
2. Investigar: provavelmente env var não estava setada e teste leu valor default errado. Corrigir env, re-habilitar teste.

**Se descoberto que `LEGACY_CREATE_MILESTONE=true` está em prod por engano:**
1. **Não rollback** — flag funcional do lado do código. Apenas mudar pra `false` em env Railway.
2. Audit log no Gobbi notificando reativação (se #713 tinha alerta de notificação).

**Se reativação manual no futuro precisa acontecer (cenário Gobbi):**
1. Seguir checklist em `docs/legacy/create-milestone-pause.md` §6 (passos formalmente documentados).
2. Re-habilitar testes alternativos (sanity check de modo 200).

**Sinal de "rollback necessário":**
- Nenhum prático esperado neste épico. Worst case = ajustar env var.

## 10. Issues do gate PO v2 endereçados

- **I-16** (MEDIUM) — **endereçamento direto:** AC-E4.5 + Story E4.S2 implementam os 3 testes automatizados que a SPEC §12.1 omitiu. Após este épico, regressão silenciosa (alguém reativa flag sem perceber) fica impossível: CI quebra.
- Nenhum outro issue específico aqui.

## 11. Estimativa

| Cenário | Dias úteis |
|---------|------------|
| Low (audit rápido, suite de testes existente) | **0.5** |
| Likely (criar suite mínima de testes, 1 ajuste de env) | **1** |
| High (sem CI, sem testes — criar tudo do zero + integrar em deploy) | **1.5** |

Risk-adjusted Pax: 1d ✓ (já contabilizado descontando 1d porque maioria já foi executada).

## 12. Sequenciamento

```
E4.S1 (audit) ─────┐
                    │
                    ├──> E4.S2 (testes regressão) ──> E4.S3 (referências cruzadas)
                    │
```

**Paralelizável:** S1 e S2 podem rodar em paralelo (1 dev faz audit, outro escreve testes). S3 é último (depende de S1 confirmar findings pra comentar em #713).

---

**Nota especial:** E4 é o épico **mais barato e mais defensivo** do conjunto. Pode ser executado a qualquer momento, inclusive antes de E0 terminar — é independente. Sugere-se rodar S2 (testes) **logo antes do deploy do E0** pra garantir que o estado atual de prod é coerente com a decisão antes de adicionar schema novo.

**Próximo passo:** `@sm *create-next-story` no E4.S2 (testes — mais valioso) primeiro, depois S1 (audit), depois S3.
