---
title: "Patch v34 → v35 — pendencia_tipo + prazo_estimado_dias"
target_workflow: "Sistema de Gestão de Whatsapp - Scraper v34"
target_nodes: ["Classificar e Enriquecer Completo", "Salvar Interação"]
created: 2026-05-13
updated: 2026-05-14
depende_de: "Migration 20260514000000_pendencia_tipo_e_prazo.sql (DB precisa ter as colunas antes do v35 escrever)"
status: "v35.json gerado em ~/Downloads/case/spalla/whatsapp-integration/. 7/8 smoke tests passing."
---

# Patch v34 → v35 — Taxonomia de Pendência + Extração de Prazo

> **ATUALIZADO 14/05:** o patch foi automatizado. Em vez de você editar 2 nodes manualmente na UI do n8n, importe o arquivo `Sistema de Gestão de Whatsapp - Scraper v35.json` (gerado em `~/Downloads/case/spalla/whatsapp-integration/`). Smoke test rodado: 7/8 casos OK (1 falso positivo herdado documentado). Comandos pra aplicar em prod estão em `~/Downloads/comandos-pra-rodar/20260514-002000-aplicar-pendencia-tipo-spalla.txt`.
>
> A seção abaixo (Mudança 1 + Mudança 2) é a **referência manual** caso queira aplicar nó-a-nó em vez de importar. Mantida pra ancorar o que o patch faz.

## Pré-requisitos

1. **Migration aplicada em prod:** `supabase/migrations/20260514000000_pendencia_tipo_e_prazo.sql` rodada (cria as colunas). Sem isso, o INSERT no Supabase vai dar erro de coluna inexistente.
2. **Backup do workflow:** export do v34 atual antes de tocar (`⋮ → Download`). Em caso de problema, rollback via re-import.
3. **Smoke test plano:** ter 1 mentorado de teste com 1 grupo conhecido pra mandar mensagens controladas pós-deploy.

## Mudança 1 — node `Classificar e Enriquecer Completo`

### Localização
Workflow `Sistema de Gestão de Whatsapp - Scraper v34` → node JavaScript chamado **`Classificar e Enriquecer Completo`**.

### O que adicionar
**Inserir DOIS blocos** no final da função, **logo ANTES da linha que monta o `registro`** (o objeto que tem `mentorado_id`, `message_id`, etc.). Encontra-se na seção que começa com:

```js
const mapaTipoParaIntencao = { ... };
classificacao.intencao_primaria = ...;

const registro = {
  mentorado_id: parseInt(mentorado.id),
  ...
};
```

Adicionar os dois blocos abaixo **entre** essas duas seções (após `intencao_primaria`, antes de `const registro =`):

### Bloco A — derivar `pendencia_tipo`

```js
// ────────────────────────────────────────────────────────────────
// Taxonomia de pendência (PRD-FILTROS-PENDENCIAS-COMBINADOS-2026-05-13)
// Cruza indicadores existentes + eh_equipe pra distinguir:
//   - duvida           : mentee perguntou
//   - solicitacao_mentee: mentee pediu material/call
//   - bloqueio         : mentee travado
//   - compromisso_equipe: equipe prometeu fazer/enviar algo
//   - cobranca_mentee  : equipe pediu algo do mentee
// ────────────────────────────────────────────────────────────────
let pendencia_tipo = null;
if (classificacao.requer_resposta || classificacao.requer_acao_equipe) {
  if (classificacao.eh_equipe) {
    if (classificacao.indicadores.planejou_acao) {
      pendencia_tipo = 'compromisso_equipe';
    } else if (classificacao.indicadores.pediu_material || classificacao.indicadores.pediu_call) {
      pendencia_tipo = 'cobranca_mentee';
    }
  } else {
    // mentee escrevendo
    if (classificacao.eh_pergunta_real) {
      pendencia_tipo = 'duvida';
    } else if (classificacao.indicadores.pediu_material || classificacao.indicadores.pediu_call) {
      pendencia_tipo = 'solicitacao_mentee';
    } else if (classificacao.indicadores.mencionou_dificuldade || classificacao.indicadores.demonstrou_travamento) {
      pendencia_tipo = 'bloqueio';
    }
  }
}
classificacao.pendencia_tipo = pendencia_tipo;
```

### Bloco B — extrair `prazo_estimado_dias`

```js
// ────────────────────────────────────────────────────────────────
// Extração de prazo. Funciona em qualquer mensagem (não só pendência).
// Retorna número de dias até o prazo declarado, ou null se não detectar.
// "amanhã"=1, "sexta"=próxima sexta (1-7), "em 3 dias"=3, "essa semana"=5.
// ────────────────────────────────────────────────────────────────
function extrairPrazoDias(texto) {
  const t = texto.toLowerCase();

  // Hoje/agora/já
  if (/\b(agora|já|hoje ainda|imediatamente|urgente)\b/.test(t)) return 0;
  if (/\b(hoje)\b/.test(t)) return 0;

  // Amanhã / depois de amanhã
  if (/\b(depois de amanhã|depois de amanha)\b/.test(t)) return 2;
  if (/\b(amanhã|amanha)\b/.test(t)) return 1;

  // "em N dia(s)/hora(s)/semana(s)"
  let m = t.match(/\bem\s+(\d+)\s+(dia|dias|hora|horas|semana|semanas)\b/);
  if (m) {
    const n = parseInt(m[1]);
    if (m[2].startsWith('semana')) return n * 7;
    if (m[2].startsWith('hora')) return 0;
    return n;
  }

  // "daqui a N..."
  m = t.match(/\bdaqui\s+a?\s*(\d+)\s+(dia|dias|semana|semanas)\b/);
  if (m) {
    const n = parseInt(m[1]);
    return m[2].startsWith('semana') ? n * 7 : n;
  }

  // Dias da semana relativos: "até segunda", "na sexta"
  const diasSem = {
    domingo: 0, segunda: 1, terça: 2, terca: 2, quarta: 3,
    quinta: 4, sexta: 5, sábado: 6, sabado: 6,
    seg: 1, ter: 2, qua: 3, qui: 4, sex: 5, sab: 6, dom: 0
  };
  m = t.match(/\b(?:até|ate|na|próxima|proxima|essa|nessa)\s+(domingo|segunda|terça|terca|quarta|quinta|sexta|sábado|sabado|seg|ter|qua|qui|sex|sab|dom)\b/);
  if (m) {
    const alvo = diasSem[m[1]];
    const hoje = new Date().getDay();
    let delta = alvo - hoje;
    if (delta <= 0) delta += 7;  // próxima ocorrência
    return delta;
  }

  // Janelas vagas
  if (/\b(essa semana|esta semana|nesta semana)\b/.test(t)) return 5;
  if (/\b(semana que vem|próxima semana|proxima semana)\b/.test(t)) return 10;
  if (/\b(esse mês|este mês|esse mes|este mes)\b/.test(t)) return 20;

  return null;
}
classificacao.prazo_estimado_dias = extrairPrazoDias(content);
```

### E adicionar ao `registro` (final do node)

Localizar o objeto `const registro = { ... }` e adicionar 3 campos no final dele, antes do fechamento `}`:

```js
const registro = {
  // ... todos os campos existentes ...
  classification: JSON.stringify(classificacao),

  // ── NOVO (Patch 2026-05-13) ────────────────────
  pendencia_tipo: classificacao.pendencia_tipo,
  prazo_estimado_dias: classificacao.prazo_estimado_dias,
  pendencia_origem: classificacao.pendencia_tipo ? 'v34_regex' : null
};
```

## Mudança 2 — node `Salvar Interação`

### Localização
Mesmo workflow → node Supabase chamado **`Salvar Interação`** (operation: `create`, tableId: `interacoes_mentoria`). Esse é o node que faz INSERT (existe também `Salvar Interação Classificada`, mas esse é UPDATE de outra pipeline — não mexer).

### O que adicionar
No painel **Fields to Send → Add Field** três vezes:

| Field Name | Field Value (expression) |
|---|---|
| `pendencia_tipo` | `={{ $json.pendencia_tipo }}` |
| `prazo_estimado_dias` | `={{ $json.prazo_estimado_dias }}` |
| `pendencia_origem` | `={{ $json.pendencia_origem }}` |

Salvar o node. Não tocar nos outros 28 campos existentes.

## Smoke Test (rodar logo após aplicar)

### Setup
- Use o seu próprio número WhatsApp num grupo de teste com mentorado de teste
- Workflow `v34` em modo **Active** após o patch
- Console SQL aberto (Supabase Dashboard)

### Casos

| # | Você manda (como "Heitor" simulado) | Esperado em `interacoes_mentoria` |
|---|---|---|
| 1 | "Te mando o dossiê amanhã" | `eh_equipe=true`, `pendencia_tipo='compromisso_equipe'`, `prazo_estimado_dias=1` |
| 2 | "Vou criar o material essa semana" | `pendencia_tipo='compromisso_equipe'`, `prazo_estimado_dias=5` |
| 3 | "Me manda o link do treino?" (do número do mentee) | `eh_equipe=false`, `pendencia_tipo='solicitacao_mentee'`, `prazo=NULL` |
| 4 | "Como faço pra postar?" (mentee) | `pendencia_tipo='duvida'` |
| 5 | "Tô travado no funil" (mentee) | `pendencia_tipo='bloqueio'` |
| 6 | "Bom dia 😊" (mentee) | `pendencia_tipo=NULL` (não é pendência) |

### Query de verificação

```sql
SELECT
  conteudo,
  eh_equipe,
  pendencia_tipo,
  prazo_estimado_dias,
  pendencia_origem,
  created_at
FROM interacoes_mentoria
WHERE created_at >= NOW() - INTERVAL '15 minutes'
ORDER BY created_at DESC;
```

Se algum caso vier diferente do esperado: **NÃO ajustar regex no banco** — ajustar no v34. O banco é só leitor.

## Backfill dos 30d anteriores ao patch

Após confirmar que o v34 está preenchendo os campos corretamente (~24h observando produção), rodar 1x:

```sql
SELECT * FROM backfill_pendencia_tipo_30d();
```

Output esperado: contadores por tipo. Ex:
```
total_processadas | duvida | compromisso | cobranca | bloqueio | solicitacao
        42        |   18   |     12      |    2     |    5     |     5
```

A função é idempotente — só atualiza linhas onde `pendencia_tipo IS NULL`. Pode rodar quantas vezes precisar.

## Rollback

Se algo quebrar pós-deploy:

1. **Workflow:** re-importar o JSON exportado antes do patch.
2. **DB:** as colunas novas são `NULL` nas linhas antigas — não afetam nada existente. Pode deixar.
3. **View `vw_god_pendencias`:** se a view nova quebrar, rodar:
   ```sql
   DROP VIEW vw_god_pendencias CASCADE;
   -- Restaurar a view anterior aplicando a migration 20260424000000_pendencias_include_team_outbound.sql novamente
   ```

## Limites conhecidos (lista de coisas pra evoluir depois)

1. **Regex de prazo não cobre datas absolutas** ("dia 15", "15/05") — mentees raramente escrevem assim, mas marcamos como gap pra eventual sprint futuro.
2. **`planejou_acao` da equipe pode pegar planejamento DO MENTEE relatado pela equipe** ("a Lara disse que vai mandar"). Falso positivo aceitável — entra na blocklist se virar barulho.
3. **Múltiplos compromissos numa mensagem** ("vou mandar dossiê amanhã e funil sexta") → cria 1 pendência só. Pra split em N, exigiria LLM — fora do escopo desta etapa.
4. **Áudio sem transcrição** chega no classifier com `content` vazio → `pendencia_tipo=null`. Pipeline de transcrição (Mac mini Tailscale / Whisper) precisa rodar ANTES desse classifier pra capturar combinados em áudio.

Limites 1-3 ficam aceitáveis na v1. Limite 4 é crítico — equipe da Case manda muito áudio. **Próximo PRD deve cobrir prioridade de transcrição pré-classifier.**
