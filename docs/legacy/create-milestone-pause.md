# LEGACY · Pausa da criação automática Spalla → ClickUp (`create-milestone`)

- **Decisão:** 2026-05-26
- **Autor:** Kaique Rodrigues
- **Documentado por:** Orion (aiox-master)
- **Status:** Pausado (código preservado, endpoint disabled)
- **Reversibilidade:** Total — basta religar a flag de ambiente

---

## 1. Contexto

Até 2026-05-26 o Spalla **criava tarefas no ClickUp automaticamente** quando uma call era agendada no Google Calendar. Fluxo:

```
Google Calendar (call agendada)
  └─> Webhook do Calendar
        └─> Spalla detecta tipo (onboarding/estrategia/apresentacao/oferta)
              └─> POST https://api.clickup.com/api/v2/list/{id}/task
                    └─> Cria MARCO (custom_item_id=1) na list do mentorado
                          dentro do folder Mentorados (90117882229)
```

Existiam **dois pontos de entrada** que disparavam essa criação:

1. **`POST /api/clickup/create-milestone`** (manual, autenticado) — usado quando alguém criava call direto na UI do Spalla.
2. **`POST /api/cron/sync-calendar-to-clickup`** (cron) — varria Google Calendar a cada N minutos e criava no ClickUp o que tivesse aparecido lá.

## 2. Por que pausamos

A nova estratégia (PRD `PRD-CLICKUP-MIRROR-100-2026-05-26.md`) define o Spalla como **espelho passivo one-way** do ClickUp:

- **Spalla NUNCA escreve no ClickUp** (read-only completo).
- Todas as criações/edições acontecem dentro do ClickUp.
- Spalla mostra tudo que está no ClickUp e é janela de leitura completa.

A criação automática de MARCO viola esse contrato — é a única ponta de escrita que sobrou. Pausamos para manter o espelho íntegro.

## 3. Por que NÃO deletamos o código

- O Gobbi (dev) sinalizou interesse em **operar 100% pelo Spalla no futuro** (cenário "Spalla autônomo").
- Quando isso acontecer, voltar a criar MARCO Spalla → ClickUp será necessário de novo.
- O código já está testado em produção desde 2026-03 e funciona.
- Custo de manter como legado: praticamente zero (uma flag de ambiente).
- Custo de reescrever do zero quando precisar: 2-3 dias.

## 4. Arquivos afetados

| Arquivo | Linha | Função | Estado |
|---|---|---|---|
| `app/backend/14-APP-server.py` | 630-694 | `create_clickup_milestone(...)` | **Preservada, marcada `@deprecated`** |
| `app/backend/14-APP-server.py` | 4668 | call interna em outro handler | Wrapper com guard `if not LEGACY_CREATE_MILESTONE` |
| `app/backend/14-APP-server.py` | 4731-4753 | `_handle_create_clickup_milestone` | Endpoint retorna `410 Gone` com hint `LEGACY_CREATE_MILESTONE=true` |
| `app/backend/14-APP-server.py` | 4755-4906 | `_handle_cron_sync_calendar_to_clickup` | Cron desativado por env `CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED=false` |
| `app/backend/14-APP-server.py` | 4884 | call dentro do cron | mesmo guard |
| `.github/workflows/cron-sync-calendar.yml` (se existir) | — | Trigger CI | Desativar via condição `if: vars.LEGACY_CREATE_MILESTONE == 'true'` |

## 5. Variáveis de ambiente envolvidas

| Var | Default novo | Antes |
|---|---|---|
| `LEGACY_CREATE_MILESTONE` | `false` | (não existia) |
| `CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED` | `false` | (não existia, cron rodava sempre) |
| `CLICKUP_API_TOKEN` | mantém | mantém |
| `CLICKUP_MENTORADOS_FOLDER_ID` | mantém (`90117882229`) | mantém |
| `CLICKUP_SYNC_TYPES` | mantém (`onboarding,estrategia,apresentacao,oferta`) | mantém |
| `CLICKUP_TASK_TYPE_ID` | mantém (`1` = milestone) | mantém |

## 6. Como reativar (passo a passo para o Gobbi)

Quando a estratégia mudar e o Spalla precisar voltar a criar MARCO no ClickUp:

### 6.1 Verificações antes de reativar

1. Confirmar que o **espelho one-way está estável** (webhook + reconciler ≥30 dias sem erro).
2. Confirmar que o **anti-loop está implementado** (mesma `god_tasks.webhook_version` + `event_id UNIQUE` que SPEC §3 descreve, mas pra escrita esses precisam ser exercitados de verdade).
3. Confirmar que o **rate limit do ClickUp ainda comporta** o volume esperado de criação (`100 req/min/token` — se Spalla cria 1 task/call, e Allin tem ~30 calls/dia, é margem ampla).
4. Confirmar que o **fluxo Calendar funciona** (token Google ainda válido).

### 6.2 Religar

```bash
# No Railway/Vercel/onde o backend roda:
LEGACY_CREATE_MILESTONE=true
CRON_SYNC_CALENDAR_TO_CLICKUP_ENABLED=true
```

Restart do backend. **Pronto.** Endpoint volta a responder 200 e cron volta a varrer Calendar.

### 6.3 Testar

```bash
# Testar manual primeiro
curl -X POST https://<spalla-host>/api/clickup/create-milestone \
  -H "Authorization: Bearer <admin-token>" \
  -d '{
    "mentee_name": "Camille Teste",
    "tipo": "onboarding",
    "data_call_iso": "2026-06-01T15:00:00Z",
    "duracao_min": 60,
    "responsavel": "queila"
  }'

# Verificar no ClickUp se MARCO apareceu na list Camille
# Se sim: cron pode rodar; se não: investigar antes de ligar cron
```

### 6.4 Atualizar SPEC

Quando reativar:
1. **Remover** este arquivo `docs/legacy/create-milestone-pause.md` (move pra `docs/legacy/archive/`)
2. **Reescrever** SPEC §4 (que hoje é só "Bootstrap inicial") pra incluir push automático limitado a milestone creation
3. **Atualizar** PRD: out-of-scope §7 sai "Criação Spalla→ClickUp", entra como objetivo OBJ-X
4. **Rodar** gate `@po *validate-prd` de novo

## 7. Cenário-gatilho para reativação

Reativar faz sentido quando **algum dos cenários abaixo ocorrer**:

- **Gobbi quer operar fora do ClickUp:** Spalla vira fonte primária, ClickUp vira read-only ou apagado.
- **Volume de calls cresce e operação manual no ClickUp vira gargalo:** ex: >50 calls/dia.
- **Spalla ganha funcionalidades que o ClickUp não tem** (ex: agendamento automático com regras de negócio Spalla) e MARCO no ClickUp passa a ser produto-final, não fonte.
- **Decisão estratégica Kaique** de migrar workspace Allin out (ex: sair do plano pago do ClickUp).

## 8. Histórico de decisões

| Data | Decisão | Quem | Razão |
|---|---|---|---|
| 2026-03 | Criar `create-milestone` + cron Calendar→ClickUp | Heitor | Operação manual de criar MARCO virou repetitivo; cron automatiza |
| 2026-05-26 | Pausar (este doc) | Kaique | Estratégia "espelho passivo one-way" — Spalla read-only completo |
| ?? | Reativar | Gobbi (provável) | Cenário §7 ocorre |

## 9. Issue rastreável

GitHub: [LEGACY] Pausar create-milestone Spalla → ClickUp (link na issue do repo `case-company/spalla-dashboard`)
Label: `legacy`, `decision-record`, `wontfix-by-design`
Status: aberta, sem prazo de resolução (rastreador de decisão arquitetural).

---

**Resumo numa frase:** O código que cria tarefa no ClickUp continua existindo no `14-APP-server.py`, mas só executa se `LEGACY_CREATE_MILESTONE=true`. Default é `false` (pausado). Reativação é flip de variável.
