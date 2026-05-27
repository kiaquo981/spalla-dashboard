---
id: E0.S8
epic: EPIC-CLICKUP-MIRROR-E0-2026-05-26
titulo: "CLI bootstrap: scripts/clickup_bootstrap_cli.py + dogfood execution"
iniciativa: "ClickUp → Spalla Mirror 100% (One-Way Passive)"
data: 2026-05-27
autor: River (aiox-sm)
status: Ready
responsavel_dev: Heitor (TBD confirmar)
qa_reviewer: TBD
prioridade: High
estimativa: "½–1 dia útil"
bloqueia:
  - E1 (todos os épicos seguintes)
dependencias:
  - E0.S7 (endpoint /api/clickup/admin/bootstrap-full deve existir e funcionar)
---

# E0.S8 — CLI bootstrap: scripts/clickup_bootstrap_cli.py + dogfood execution

## Histórico de revisões

| Versão | Data | Autor | Resumo |
|--------|------|-------|--------|
| v1.0 | 2026-05-27 | River (aiox-sm) | Draft inicial — última story do épico E0. |
| v1.1 | 2026-05-27 | River (aiox-sm) | Correções C1..C5 após gate QA round 1: chmod via git update-index, TTY guard ANSI, JSONL uniforme, --max-wait + timeout, auth verify T0. Status → Ready. |

QA Review v1: CONCERNS (5 issues endereçados em v1.1) — gate QA `QA-GATE-CLICKUP-MIRROR-E0.S8-2026-05-26.md`.

---

## User Story

Como operador (Kaique ou Mariza), quero um CLI script `scripts/clickup_bootstrap_cli.py` que dispara o endpoint `POST /api/clickup/admin/bootstrap-full` e monitora o progresso, para que eu possa rodar o dry-run e o bootstrap real sem precisar de ferramentas externas como Postman ou curl manual, e para que o épico E0 fique encerrado com a execução real validada.

---

## Contexto e motivação

O endpoint de bootstrap (E0.S7) é assíncrono: dispara o job e retorna imediatamente com `{job_id, started_at, estimated_duration_min}`. O bootstrap leva 1h30-2h. O operador precisa de uma interface que:

1. Lance o job (ou dry-run) com um único comando.
2. Faça polling de progresso até o job terminar ou falhar.
3. Emita output legível em terminal e, opcionalmente, JSONL para CI/logging Railway.
4. Seja stdlib-only (sem dependências externas) — o dev pode rodar direto no Railway via `python scripts/clickup_bootstrap_cli.py`.

Esta é a **última story do épico E0** — ela também representa o dogfood da iniciativa: bootstrapear o workspace Allin real pela primeira vez.

---

## Acceptance Criteria

**AC1** — Script criado em `scripts/clickup_bootstrap_cli.py`; `git ls-files --stage scripts/clickup_bootstrap_cli.py` retorna `100755 ...` (bit executável registrado no git via `git update-index --chmod=+x`).

**AC2** — Script tem shebang `#!/usr/bin/env python3` na linha 1 e usa apenas stdlib (sem `import` de terceiros).

**AC3** — `python scripts/clickup_bootstrap_cli.py --help` exibe uso sem erro. Argumentos obrigatórios:
- `--url URL` — base URL do backend Spalla (ex: `https://spalla-prod.railway.app`)
- `--token TOKEN` — JWT ou API key de autenticação

Argumentos opcionais:
- `--dry-run` — dispara `dry_run=true`; exibe contagens e sai sem polling de status
- `--scope {full,structure_only}` — default `full`
- `--json` — saída JSONL em vez de texto formatado (compatível com CI/log Railway)
- `--interval SECONDS` — intervalo de polling em segundos (default: 15)
- `--max-wait SECONDS` — tempo máximo de espera total em segundos (default: 7200 = 2h); exit 124 em timeout

**AC4** — `--token` é enviado como `Authorization: Bearer <token>`. Backend aceita esse formato via `check_auth_any()` (confirmado: `14-APP-server.py` linha 238-251 usa `auth_header.startswith('Bearer ')` como primeiro mecanismo; E0.S7 deve usar o mesmo decorator — verificar antes da impl via T0).

**AC5** — Dry-run (`--dry-run`): script dispara `POST /api/clickup/admin/bootstrap-full?dry_run=true`, exibe o JSON de contagens retornado pelo endpoint (members, spaces, folders, lists, views, tasks, comments, attachments, time_entries, estimated_real_run_duration_min) e sai com exit 0.

**AC6** — Run real (sem `--dry-run`): script dispara o job, exibe a linha de início com `job_id` + `estimated_duration_min`, e entra em loop de polling via `GET /api/admin/clickup/health` (ou endpoint equivalente definido em E0.S7) a cada `--interval` segundos.

**AC7** — Progresso exibido em cada poll: fase atual (`current_phase`), contadores acumulados (`tasks_processed`, `events_replayed` ou equivalente definido em E0.S7), tempo decorrido, tempo estimado restante.

**AC8** — Exit codes:
- `0` — job concluído com sucesso (`outcome == 'finished'`)
- `1` — job concluído com erros (`outcome == 'finished_with_errors'`) ou backend unreachable (5 polls consecutivos falhos)
- `2` — job falhou (`outcome == 'error'` ou `'aborted'`)
- `124` — timeout atingido (`--max-wait` expirado)

**AC9** — Modo `--json`: output exclusivamente JSONL (uma linha JSON por evento — início, cada poll, fim). Schema fixo por linha:
```json
{"ts": "ISO8601", "current_phase": "tasks|comments|...|null", "counters": {...}, "outcome": null}
```
Última linha obrigatoriamente tem `outcome != null`, com valor em `{'finished', 'finished_with_errors', 'error', 'aborted', 'timeout'}`. Nenhum texto fora do JSONL é emitido no stdout quando `--json` está ativo; warnings/erros vão para stderr.

**AC10** — Script trata erros de rede graciosamente: timeout de conexão (30s), backend retornando 4xx/5xx, JSON inválido. Não trava; imprime mensagem de erro no stderr e conta como poll falho para o limiar de `backend_unreachable` (5 consecutivos).

**AC11** — Timeout absoluto: quando `--max-wait` expira antes do job terminar, script imprime mensagem final (ou última linha JSONL com `outcome='timeout'`) e sai com exit 124.

**AC12** — Cores ANSI aplicadas somente se `sys.stdout.isatty()` retorna `True`. Em CI, pipeline Railway, ou redirecionamento para arquivo, output é texto plano sem sequências de escape. Quando `--json` está ativo, cores são suprimidas independentemente do TTY.

---

## Tasks

- [ ] **[T0 — AUTH VERIFY — ANTES DE IMPLEMENTAR]** Verificar em E0.S7 (implementação real de `clickup_bootstrap.py`) e em `14-APP-server.py` que o handler de `POST /api/clickup/admin/bootstrap-full` usa `check_auth_any(self.headers)` como primeiro gate de autenticação. Documentar o achado em comentário no topo do script CLI. Se o endpoint usar decorator diferente (ex: só `X-API-Key`), ajustar AC4 antes de continuar.
  - Resultado esperado: handler usa `check_auth_any` → `Bearer` funciona.
  - Se diferente: abrir issue + notificar SM antes de codar a CLI.

- [ ] Criar `scripts/clickup_bootstrap_cli.py` com shebang `#!/usr/bin/env python3`

- [ ] Implementar parsing de argumentos (`argparse`):
  - `--url` (required)
  - `--token` (required)
  - `--dry-run` (flag, store_true)
  - `--scope {full,structure_only}` (default: full)
  - `--json` (flag, store_true)
  - `--interval SECONDS` (default: 15, type=int)
  - `--max-wait SECONDS` (default: 7200, type=int)

- [ ] Implementar helper `_color(s, code)`:
  ```python
  def _color(s, code):
      """Apply ANSI color only for TTY. Suppressed in --json mode and non-TTY."""
      if sys.stdout.isatty() and not _json_mode:
          return f'\033[{code}m{s}\033[0m'
      return s
  ```
  Códigos usados: `32` (verde — sucesso), `33` (amarelo — em andamento), `31` (vermelho — erro), `1` (bold).

- [ ] Implementar `_request(method, url, headers, body=None, timeout=30)` usando `urllib.request` — wrapper stdlib sem dep externa. Retorna `(status_code, dict_or_None)`. Captura `URLError`, `HTTPError`, JSON decode error — nunca levanta exceção pro caller.

- [ ] Implementar `run_dry_run(base_url, token, scope)`:
  - `POST {base_url}/api/clickup/admin/bootstrap-full?dry_run=true&scope={scope}`
  - Header: `Authorization: Bearer {token}`
  - Exibe contagens retornadas ou emite JSONL com `outcome='finished'`
  - Sai com exit 0 em sucesso, exit 2 em falha HTTP

- [ ] Implementar `run_bootstrap(base_url, token, scope, interval, max_wait, json_mode)`:
  - Dispara POST e obtém `job_id` + `estimated_duration_min`
  - Loop de polling via health/status endpoint (definido em E0.S7)
  - Contador de polls consecutivos falhos (limiar 5 → exit 1, `outcome='backend_unreachable'`)
  - Verificar `time.time() - start > max_wait` a cada iteração → exit 124, `outcome='timeout'`
  - Mapear `outcome` final para exit code (AC8)

- [ ] Implementar output JSONL (`--json`):
  - Uma linha por evento: `{"ts": "...", "current_phase": "...", "counters": {...}, "outcome": null_or_string}`
  - Última linha com `outcome != null`
  - `print(json.dumps(line), flush=True)` — stdout; erros de rede no stderr

- [ ] Output texto (sem `--json`):
  - Linha de início: `[HH:MM:SS] Bootstrap job_id=<id> iniciado. Estimado: <N> min`
  - Cada poll: `[HH:MM:SS] Phase: <phase> | Tasks: <n> | Elapsed: <Xm> | Est. remaining: <Ym>`
  - Linha final: status colorido (verde = finished, vermelho = error/aborted, amarelo = finished_with_errors)

- [ ] Registrar bit executável via git:
  ```bash
  git update-index --chmod=+x scripts/clickup_bootstrap_cli.py
  ```
  Verificar com `git ls-files --stage scripts/clickup_bootstrap_cli.py` → deve retornar `100755`.

- [ ] Teste manual dry-run em staging:
  ```bash
  python scripts/clickup_bootstrap_cli.py \
    --url https://<staging-url> \
    --token <jwt-ou-api-key> \
    --dry-run
  ```
  Verificar: exibe contagens, exit 0.

- [ ] Teste manual `--json` em staging:
  ```bash
  python scripts/clickup_bootstrap_cli.py \
    --url https://<staging-url> \
    --token <jwt-ou-api-key> \
    --dry-run --json | python -m json.tool
  ```
  Verificar: cada linha é JSON válido, última linha tem `outcome != null`.

- [ ] Confirmar que CI/Railway não recebe ANSI:
  ```bash
  python scripts/clickup_bootstrap_cli.py --url ... --token ... --dry-run | cat
  ```
  Output deve ser texto plano sem `\033[`.

- [ ] Adicionar entrada no Runbook (`docs/RUNBOOK-CLICKUP-MIRROR.md` §Bootstrap):
  ```
  ### Executar dry-run
  python scripts/clickup_bootstrap_cli.py --url $SPALLA_URL --token $BOOTSTRAP_TOKEN --dry-run

  ### Executar bootstrap real
  python scripts/clickup_bootstrap_cli.py --url $SPALLA_URL --token $BOOTSTRAP_TOKEN

  ### Com JSONL para log
  python scripts/clickup_bootstrap_cli.py --url $SPALLA_URL --token $BOOTSTRAP_TOKEN --json 2>&1 | tee bootstrap-$(date +%Y%m%d).jsonl
  ```
  Incluir exemplo de output JSONL de cada linha.

- [ ] **[DOGFOOD — janela de manutenção com Mariza]** Executar dry-run real em produção (Supabase Case `knusqfbvhsqworzyhvip`):
  - Confirmar contagens com Kaique (bate com ClickUp?)
  - Aprovar execução real
  - Executar bootstrap real com `--json 2>&1 | tee bootstrap-prod-$(date +%Y%m%d).jsonl`
  - Validar `outcome='finished'` na última linha

- [ ] Abrir PR cross-fork com o script:
  ```bash
  git push origin feature/e0-s8-cli-bootstrap
  gh pr create --repo case-company/spalla-dashboard --base develop \
    --title "feat(E0.S8): CLI bootstrap script clickup_bootstrap_cli.py" \
    --body "Story E0.S8 — última story do épico E0. Ver docs/stories/STORY-CLICKUP-MIRROR-E0.S8-cli-bootstrap.md"
  ```

- [ ] Marcar DoD do épico E0: "E0.S8 CLI bootstrap concluído — dogfood executado ✓"

---

## Arquivos principais

| Arquivo | Ação | Notas |
|---------|------|-------|
| `scripts/clickup_bootstrap_cli.py` | NEW | stdlib-only, shebang, chmod 755 |
| `docs/RUNBOOK-CLICKUP-MIRROR.md` | EDIT | Adicionar seção §Bootstrap com exemplos |

---

## Dev Notes

**stdlib-only obrigatório:** Railway Railway não garante deps instaladas para scripts avulsos. Usar `urllib.request`, `argparse`, `json`, `time`, `sys`, `datetime`. Nenhum `requests`, `httpx` ou similar.

**Bit executável via git (não chmod):** `chmod +x` muda permissão no filesystem local mas não persiste no git. O correto é `git update-index --chmod=+x scripts/clickup_bootstrap_cli.py` — isso grava o modo `100755` no índice do git e fica no repositório. Verificar antes do PR: `git ls-files --stage scripts/clickup_bootstrap_cli.py` deve mostrar `100755`.

**Helper `_color` — escopo do `_json_mode`:** a variável `_json_mode` pode ser um `bool` de módulo setado no `main()` antes de qualquer output. Alternativamente, passar `json_mode` como argumento para `_color`. O importante é que `_color` nunca emita ANSI quando `--json` estiver ativo, mesmo que o terminal seja TTY.

**JSONL vs JSON:** `--json` não emite um único objeto JSON ao final — emite uma linha por evento durante a execução (polling em tempo real). Isso permite `tail -f`, streaming via Railway logs, e parsing incremental. O caller que quiser o resumo final lê só a última linha.

**Schema JSONL por linha:**
```json
{
  "ts": "2026-05-27T10:30:00.000Z",
  "current_phase": "tasks",
  "counters": {
    "tasks_processed": 1240,
    "comments_processed": 0,
    "events_replayed": 1240
  },
  "outcome": null
}
```
Última linha (job finalizado):
```json
{
  "ts": "2026-05-27T12:10:00.000Z",
  "current_phase": "done",
  "counters": {"tasks_processed": 4823, "comments_processed": 12440, "events_replayed": 17204},
  "outcome": "finished"
}
```

**Endpoint de polling:** E0.S7 deve expor algum endpoint de status. Candidatos: `GET /api/admin/clickup/health` (retorna `bootstrap.status + events_replayed` conforme SPEC §6.2) ou endpoint dedicado por `job_id`. O dev confirma no T0 ou ao integrar com E0.S7. Se `GET /api/admin/clickup/health` for usado, extrair `bootstrap.status` e `bootstrap.events_replayed` do JSON.

**`--max-wait` e backend_unreachable:**
- Verificar `time.time() - start_time > max_wait` a cada iteração do loop antes de dormir.
- Contador `consecutive_failures` incrementa em erro de rede ou HTTP 5xx. Zera em poll bem-sucedido.
- `consecutive_failures >= 5` → exit 1, `outcome='backend_unreachable'`.

**Exit code 124:** convenção POSIX de timeout (mesmo que `timeout(1)` usa). Pipelines Railway/CI conhecem esse código.

**[C5 — Auth verify — achado em E0.S7 v1.1]:** `check_auth_any()` em `14-APP-server.py` aceita `Authorization: Bearer <token>` como primeiro mecanismo (JWT) ou `X-API-Key: <key>` como segundo. O SPEC §4.1 documenta "Auth: check_auth_any() + role admin" para o endpoint bootstrap-full. A CLI usa `Bearer` — funciona desde que o token JWT seja de usuário com `role=admin` (ou API key com role admin). Verificar no T0 que E0.S7 não adiciona camada adicional de autenticação além de `check_auth_any`.

---

## Rollback

Este story cria apenas um arquivo Python novo em `scripts/` e um aditivo no Runbook — nenhum schema ou dado de produção é tocado. Rollback = `git revert` do commit ou remoção do arquivo. O dogfood (bootstrap real) tem rollback próprio documentado no épico E0 §9.

---

## Requisitos de teste

**Smoke test (obrigatório antes do dogfood):**
```bash
# 1. Verificar bit executável no git
git ls-files --stage scripts/clickup_bootstrap_cli.py
# Esperado: 100755 <hash> 0	scripts/clickup_bootstrap_cli.py

# 2. Help funciona
python scripts/clickup_bootstrap_cli.py --help

# 3. Dry-run texto (TTY)
python scripts/clickup_bootstrap_cli.py --url <staging> --token <tok> --dry-run

# 4. Dry-run JSONL (validar schema)
python scripts/clickup_bootstrap_cli.py --url <staging> --token <tok> --dry-run --json \
  | python3 -c "import sys,json; [json.loads(l) for l in sys.stdin]; print('JSONL OK')"

# 5. Sem ANSI em não-TTY
python scripts/clickup_bootstrap_cli.py --url <staging> --token <tok> --dry-run | cat \
  | grep -c $'\033\[' && echo "FAIL: ANSI encontrado" || echo "PASS: sem ANSI"

# 6. --max-wait curto dispara exit 124
python scripts/clickup_bootstrap_cli.py --url <staging> --token <tok> --max-wait 1; echo "exit: $?"
# Esperado: exit 124 (job real leva mais de 1s)
```

**Validação JSONL — última linha tem outcome:**
```bash
python scripts/clickup_bootstrap_cli.py --url <staging> --token <tok> --dry-run --json \
  | tail -1 | python3 -c "import sys,json; d=json.loads(sys.stdin.read()); assert d['outcome'] is not None, 'outcome null na ultima linha'; print('PASS outcome:', d['outcome'])"
```

---

## Riscos e mitigações

| Risco | Probabilidade | Mitigação |
|---|---|---|
| Endpoint de polling (E0.S7) não expõe `current_phase` no schema esperado | Média | T0 obrigatório: verificar schema do endpoint antes de codar o parser; ajustar `_parse_status()` conforme resposta real |
| Bootstrap real leva >2h (`--max-wait` default estoura) | Baixa (workspace ~5k tasks) | Dry-run primeiro estima duração; se estimativa >1h50, aumentar `--max-wait` antes de rodar real |
| Token expira durante o polling (JWT com TTL curto) | Baixa (API keys não expiram) | Documentar no Runbook: usar API key para bootstrap (não JWT de sessão) |
| 5 polls consecutivos falhos = backend_unreachable (Railway restart natural) | Baixa-média | Aumentar limiar ou `--interval` se Railway tem restarts frequentes; Railway Railway Railway geralmente reinicia em <30s |

---

## Definition of Done

- [ ] AC1 verificado — `git ls-files --stage` retorna `100755`
- [ ] AC2 verificado — shebang presente, zero imports de terceiros
- [ ] AC3 verificado — `--help` funciona
- [ ] AC4 verificado — T0 confirmou que E0.S7 usa `check_auth_any`; `Bearer` aceito
- [ ] AC5 verificado — dry-run exibe contagens e sai exit 0
- [ ] AC6 verificado — run real inicia polling após job disparado
- [ ] AC7 verificado — polling exibe fase + contadores + tempo
- [ ] AC8 verificado — exit codes corretos (0/1/2/124)
- [ ] AC9 verificado — JSONL válido linha a linha; última tem `outcome != null`
- [ ] AC10 verificado — erros de rede não travam o script
- [ ] AC11 verificado — `--max-wait 1` dispara exit 124
- [ ] AC12 verificado — sem ANSI em pipe/não-TTY e em `--json`
- [ ] Runbook atualizado com seção Bootstrap (exemplos de dry-run, real, JSONL)
- [ ] Dogfood executado: dry-run em prod confirmado com Kaique/Mariza; bootstrap real rodou com `outcome='finished'`
- [ ] PR cross-fork aberto: `kiaquo981/spalla-dashboard → case-company/spalla-dashboard:develop`
- [ ] DoD do épico E0 atualizado: "E0.S8 concluído ✓"

---

## Dependências e sequenciamento

**Depende de:**
- E0.S7 (endpoint `POST /api/clickup/admin/bootstrap-full` deve existir, funcionar, e ter endpoint de status/health)

**Bloqueia:**
- Dogfood do épico E0 (execução real do bootstrap) → E1 (webhook handler) só começa após bootstrap real terminar (conforme SPEC §11.3)

**Nota I-13 do gate PO v2:** deletar webhook antigo do ClickUp (se existir) ANTES do bootstrap é responsabilidade do operador no cutover — documentar no Runbook como passo 0 do Bootstrap real.

---

## Estimativa

**½–1 dia útil** (script stdlib Python + integração com E0.S7 + dogfood).

Cenário low: ½ dia (E0.S7 expõe schema limpo, polling funciona direto, dogfood dry-run + real sem surpresa).
Cenário high: 1 dia (schema de status de E0.S7 requer ajuste, ou bootstrap real tem throttling inesperado que exige rerun).
