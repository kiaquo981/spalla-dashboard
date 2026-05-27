---
story_id: E0.S8
story_title: "CLI script scripts/clickup_bootstrap_cli.py + dogfood execution"
epic: EPIC-CLICKUP-MIRROR-E0-schema-bootstrap
gate_type: preview
gate_date: 2026-05-27
reviewer: Quinn (aiox-qa)
decision: CONCERNS
---

# QA Preview-Gate — E0.S8 (CLI Bootstrap)

## Decisão

**CONCERNS** — story tecnicamente sólida (stdlib-only validado, 10 ACs binários, token security explícito, runbook listado). Recomendo ajustes pequenos antes de @dev começar — não bloqueia, mas previne retrabalho na implementação.

---

## 1. Validações que PASS

| Item | Verdade |
|------|---------|
| Stdlib-only real | PASS — T2.1 lista exatamente `argparse + urllib.request + urllib.parse + json + time + sys + os`. Zero deps novas. Risco "stdlib violado" travado. |
| 10 ACs binários e testáveis | PASS — todos com critério verificável (saída contém X / exit code != 0 / urlopen chamado N× / parseável por json.loads). Sem AC vago tipo "deve ser bom". |
| Token security (AC implícito) | PASS — T2.10 + Dev Notes "Restrições técnicas" + Riscos linha 300 explicitam "NUNCA imprimir token", mascarar como `***`. Cobertura defensiva forte. |
| Runbook claro pra ops | PASS — Dev Notes lista 6 seções mínimas (Quando usar / Pré-req / Passo a passo / Monitoramento / Travou / Rollback). T5 chama o arquivo. |
| Padrão PR cross-fork | PASS — T8 + Dev Notes linhas 262-267 reforçam `upstream` + `--repo case-company` + `--head feature/...` (NÃO `kiaquo981:`). Lição já internalizada do épico. |
| Rollback | PASS — `git revert` desfaz os 3 arquivos; backend (E0.S7) intacto; bootstrap é idempotente. |
| Idempotência da retry | PASS — riscos cobrem `--interval 0` em testes; loop real usa `time.sleep`. |

---

## 2. CONCERNS (resolver antes de @dev pegar a story)

### C1 — `chmod +x` como AC é frágil em Git (AC1)
**Issue:** AC1 exige que o arquivo esteja com bit executável commitado. Git só preserva o bit `+x` se:
1. `core.fileMode = true` no repo (default sim, mas alguns devs desabilitam em macOS↔WSL),
2. O bit é setado ANTES do `git add` inicial,
3. OS de quem clona suporta (Windows sem WSL ignora).

**Risco:** @dev roda `chmod +x` localmente, faz `git add`, mas se já tinha adicionado sem o bit, o Git não detecta a mudança de modo a não ser com `git update-index --chmod=+x`. CI em Linux pode passar; dev em outro OS clonando pode falhar `--help`.

**Recomendação:**
- Adicionar à T3: `git update-index --chmod=+x scripts/clickup_bootstrap_cli.py` para garantir bit no index.
- Verificar via `git ls-files --stage scripts/clickup_bootstrap_cli.py` retorna `100755` (não `100644`).
- AC1 deveria testar `python3 scripts/clickup_bootstrap_cli.py --help` (que funciona com ou sem `+x`) E `test -x scripts/clickup_bootstrap_cli.py` como check secundário, em vez de só `chmod +x` como evidência.

### C2 — Cores ANSI em Railway/CI sem TTY (Dev Notes linha 303)
**Issue:** Risco está listado ("ANSI quebrando em Windows"), mas a mitigação `sys.stdout.isatty()` aparece só no risco — não é AC. Logs do Railway/Vercel/GitHub Actions geralmente NÃO são TTY → ANSI vira `[32m` literal poluindo log.

**Recomendação:**
- Promover a mitigação a sub-task de T2.7: "se `not sys.stdout.isatty()` então não emitir ANSI".
- OU adicionar AC11 binário: "Quando stdout não é TTY (testar com pipe), saída não contém `\033[`".
- Story documenta no Runbook que em CI/Railway logs **a cor cai automaticamente** (gerencia expectativa do ops).

### C3 — `--json`: linha-por-linha vs array (AC9 ambíguo na borda)
**Issue:** AC9 diz "cada update é impresso como linha JSON válida" → claramente JSONL (uma linha por update). Bom. **Mas** o "resumo final" do AC6 ("Imprime resumo final ao término") em modo `--json` deve ser:
- (a) última linha JSONL com um `outcome=finished` final, OU
- (b) header humano suprimido + só JSONL, OU
- (c) emite um envelope final `{"summary": {...}}`?

Story não decide. Risco: dev escolhe (c), `jq` pipe quebra esperando schema uniforme.

**Recomendação:** Decisão arbitrada (autonomous):
- `[AUTO-DECISION] Como o "resumo final" se comporta em --json? → JSONL uniforme: cada linha tem o mesmo schema {"phase","counters","elapsed_s","outcome"}. Linha final tem outcome != "running". Sem envelope summary separado. (reason: jq-friendly, AC9 explícito "compatível com jq em pipe", evita schema-switching mid-stream)`
- Documentar isso como T2.7b ou nota em AC9.

### C4 — `--watch` sem timeout máximo
**Issue:** AC6 diz para `--watch` no estado finito (`outcome in finished/error/aborted`). **Não há timeout absoluto.** Se backend cair, `_get_status` retorna None, loop faz `continue`, e o CLI roda **para sempre** (ou até o ops dar Ctrl+C).

**Risco:** Ops esquece terminal aberto overnight; em CI script trava o pipeline.

**Recomendação:**
- Adicionar `--max-wait` (default 7200s = 2h, > estimated_duration_min=90); ao estourar, sai com exit code != 0 + mensagem "timeout aguardando outcome".
- OU contador de "N polls consecutivos com state=None" → bail-out (ex: 12 falhas = 1min sem resposta no interval default).
- Documentar no Runbook seção "Se o job travar".

### C5 — Auth: qual é o "admin token"?
**Issue:** AC4 + Dev Notes referenciam `SPALLA_ADMIN_TOKEN` + header `Authorization: Bearer <token>`. **Mas a app Spalla está atrás do Vercel** com auth próprio (`fe_admin` cookie HMAC visto na memória do feed-editorial, e o dashboard usa Supabase JWT?). Story assume bearer custom — verdade?

**Risco:** Dev implementa Bearer, endpoint da E0.S7 espera cookie de admin / outro mecanismo → 401 mascarado como "token inválido". Ops culpa o CLI.

**Recomendação:**
- @dev confirma com a story E0.S7 (já mergeada) qual é o auth EXATO do `POST /api/clickup/admin/bootstrap-full`. Se for cookie, CLI precisa `--cookie` ou `--token` que vira `Cookie:` header.
- Adicionar nota em Dev Notes "Auth": "Verificar implementação real de E0.S7 antes de codificar — Bearer é assumido mas pode ser cookie de admin".
- Se for atrás de Vercel preview com Vercel SSO, CLI nunca vai funcionar contra preview (só prod) → documentar.

---

## 3. NICE-TO-HAVE (não bloqueia, anota só)

- **N1** — `--insecure`/`-k` flag pra ignorar SSL self-signed em staging interno (urllib levanta `ssl.SSLCertVerificationError` em hosts internos sem cert válido). Nem todos os ops vão querer rodar `SSL_CERT_FILE=...`.
- **N2** — Sinalização SIGINT/Ctrl+C amigável: capturar `KeyboardInterrupt` no loop de watch e imprimir "interrupted, job continua rodando no servidor — re-anexe com `--watch --job-id <id>`". Mas requer `--job-id` argv, que a story não tem. Pode ficar pra E1.
- **N3** — Output em modo TTY usa `\r` pra atualizar última linha (em vez de N linhas) — UX mais limpa. Opcional.

---

## 4. Test Coverage — AC10 review

| Cenário AC10 exige | Coberto em T4 | Verdade |
|--------------------|---------------|---------|
| (a) success single-shot | T4.2 | PASS |
| (b) error 401 sai != 0 | T4.3 | PASS |
| (c) watch até `finished` | T4.4 | PASS |
| (d) JSON parseável | T4.5 | PASS |
| Bonus: missing host (AC3) | T4.6 | extra PASS |
| Bonus: missing token (AC4) | T4.7 | extra PASS |
| Bonus: dry-run prop (AC7) | T4.8 | extra PASS |
| Bonus: scope prop (AC8) | T4.9 | extra PASS |

**Verdade:** 8 testes pra 4 exigidos. Cobertura forte. Pega C4 (timeout do watch): falta `test_watch_timeout` — se C4 for aceito, adicionar à T4.

---

## 5. Resumo dos issues binários

| ID | Severidade | AC afetado | Ação |
|----|------------|-----------|------|
| C1 | MEDIUM | AC1 | Adicionar `git update-index --chmod=+x` à T3; trocar evidência de AC1 |
| C2 | LOW | (novo AC11) | Adicionar fallback `isatty()` e/ou novo AC pra ANSI suprimido em pipe |
| C3 | MEDIUM | AC9 | Decisão arbitrada: JSONL uniforme c/ outcome no schema (registrada acima) |
| C4 | MEDIUM | AC6 | Adicionar `--max-wait` ou bail-out por N falhas consecutivas + AC |
| C5 | HIGH-condicional | AC5/AC6 | @dev VERIFICA contra E0.S7 mergeada qual é o auth real ANTES de codificar |

---

## 6. Decisão final

**CONCERNS** — story está em ótimo estado e pode ir pra @dev. **Recomendo** o SM (River) ou @dev resolver C1, C3, C4, C5 antes do primeiro commit (5min de edição na story salva 30min de retrabalho).

- Se C5 for confirmado como "Bearer" pela E0.S7 → C5 cai pra LOW.
- Se @dev aceitar a [AUTO-DECISION] de C3 → C3 fecha sem mudança na story (só adiciona nota).
- C1 e C4 são mecânicos, ~5 linhas cada.

**Não é FAIL** porque nenhum dos 5 issues é blocker técnico — todos são clarificações que evitam ambiguidade. Implementação saindo do jeito que está escrito **provavelmente passa** os 10 ACs originais, mas pode quebrar em prod (C2/C4/C5) ou em outro OS (C1).

---

## Constraints honored

- Não modifiquei código fonte.
- Não modifiquei a story (autorizado só QA Results, e story está em Draft com SM — vou deixar SM/dev integrarem os pontos).
- Não fiz commit.
- Lições da sessão validadas:
  - L1 (stdlib-only): PASS
  - L2 (cross-fork): PASS
  - L3 (ACs binários): PASS com 4 melhorias
  - L4 (permission to fail): C5 é exatamente isso — não inventei que é Bearer, apontei como hipótese a verificar
  - L5 (token security): PASS forte
