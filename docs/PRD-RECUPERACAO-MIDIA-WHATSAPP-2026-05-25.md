---
title: "PRD — Recuperação de Mídia WhatsApp na Ficha do Mentorado"
created: 2026-05-25
source: "Briefing Kaique 23-25/05 (mídia da ficha não toca/não aparece)"
participantes: Kaique Rodrigues
status: em-andamento
epic_ref: EPIC 3 (WhatsApp/Inteligência) do PRD-SPALLA-V2-ONBOARDING-CALL-27-03
prs: ["#690","#691","#692","#693","#694","#696","#697","#700","#701"]
---

# PRD — Recuperação de Mídia WhatsApp na Ficha do Mentorado

> "organize uma melhoria nessa view de Whatsapp dentro de cada ficha do mentorado no spalla, hoje não mostram midias e nem reproduzem audios e a UX e navegação é um lixo (...) as midias tem uma rota com a hetzner storage, precisa conectar aqui tbm."
> — Kaique, 23/05

> "não consigo baixar, ver, reproduzir, nada, nem imagem, nem audio, nada, não resolveu nada não"
> — Kaique, 25/05 (antes dos fixes de assinatura S3)

---

## PRINCÍPIO CENTRAL

A aba WhatsApp da ficha do mentorado tem que ter **paridade total com o chat completo** — áudio toca com waveform, imagem/vídeo/documento renderizam inline, alinhamento de bolhas correto. Mídia é contexto de mentoria; se a equipe não consegue ouvir o áudio que a mentorada mandou, perde informação que afeta a entrega.

---

## DIAGNÓSTICO — as 6 causas (todas confirmadas com dados de produção)

A "mídia não aparece" não era um bug, era **uma cadeia de seis**. Cada camada escondia a próxima.

### 1. Frontend: render degradado vs chat completo (#690/#691/#692)
- Normalização de tipo do WhatsApp quebrada: tipos crus (`audioMessage`, `imageMessage`, `conversation`, `ptt`) caíam num `Set` de formas curtas que nunca batia → tudo virava texto → áudio aparecia como "[Áudio]" literal.
- Detecção de equipe por name-match frágil corrompia alinhamento e o badge "sem resposta".
- Tipos sem conteúdo visível (`reactionMessage`, `secretEncryptedMessage`, `protocolMessage`, `senderKeyDistributionMessage`) viravam bolhas vazias.
- Builder de mídia paralelo (`_buildDetailMediaUrl`) divergia do chat completo. **Correção:** a ficha passou a reusar `loadWaMedia(_waDbToEvolutionFormat(row))` — mesmo pipeline do chat.

### 2. Deploy: produção não recebia os fixes (#693)
- O Vercel (frontend) e o Railway (backend) deployam de `main`. Os PRs estavam indo pra `develop` → só geravam preview. Produção ficou parada em 21/05 enquanto se testava build velha.

### 3. Backend: assinatura S3 não URI-encodava a key (#694)
- `canonical_uri` na assinatura AWS SigV4 ia sem encode. Todo grupo WhatsApp tem `@g.us` → `@` não-encodado quebra a assinatura → **403 SignatureDoesNotMatch** em todo PUT (ingest) e GET (stream) de mídia de grupo.

### 4. Backend: presigned URL precisava de UNSIGNED-PAYLOAD (#696)
- O `/api/media/stream` usa presigned URL (querystring auth). O código punha `payload_hash = sha256('')`; presigned exige `'UNSIGNED-PAYLOAD'`. Sem isso, 403 no stream mesmo com o encode do #694.

### 5. Backend: servidor single-thread saturava (#697)
- `http.server.HTTPServer` processa 1 request por vez. A ficha abre disparando dezenas de `/api/media/stream` + `fetchProfilePictureUrl`; enfileiravam e os que passavam de ~15s estouravam o timeout do proxy Railway → 502 (que o browser reporta como erro CORS). **Correção:** `ThreadingHTTPServer`.

### 6. Backend: key reconstruída não bate (ts-drift + UUID errado) (#700/#701)
- A mídia histórica **está no bucket** (970+ objetos), mas:
  - **ts-drift:** o worker nomeia o arquivo com o timestamp de processamento (~1-2,5s após a mensagem); o frontend reconstrói a key com o timestamp da mensagem → erra por segundos.
  - **UUID errado:** a mídia foi salva sob o UUID da instância dona do grupo (ex.: producao002 = `51328017`), mas o frontend usa outro UUID quando o cache de `_resolveChatInstanceUuid` não está quente.
- **Correção:** quando a key dá 404, o backend lista o prefixo `evolution-api/{uuid}/{chatId}/{type}/` e casa pelo `message_id` (ignorando ts e extensão), tentando o UUID da key **e** o UUID resolvido via RPC `resolve_instance_for_group(chatId)`.

---

## ESTADO ATUAL (25/05)

| Categoria | Estado |
|---|---|
| Render da ficha (tipo, player, alinhamento) | ✅ resolvido (#690-692) |
| Pipeline de deploy entendido (Vercel+Railway de `main`) | ✅ |
| Assinatura S3 (PUT + stream) | ✅ resolvido (#694, #696) |
| Concorrência do servidor (502) | ✅ resolvido (#697) |
| Mídia no bucket recuperável (ts-drift + UUID) | ✅ #700 mergeado, #701 em revisão |
| Mídia NOVA (pós-fix) sobe e toca | ✅ confirmado (áudios de 25/05) |

---

## PENDÊNCIA — backlog de 618 mídias que NUNCA subiram

- 618 mensagens com `media_stored=false` e `media_storage_last_error = "S3 upload failed: HTTP Error 403"` — falharam no ingest **enquanto a assinatura estava quebrada** (antes do #694). Não estão no bucket.
- Recuperáveis **apenas** via re-ingest a partir da URL CDN do WhatsApp (`mmg.whatsapp.net`), e **apenas** as cujo CDN ainda não expirou (~últimas 24-48h). As mais antigas estão perdidas (sem fonte).

### Plano de re-ingest (a executar)
1. Query: `whatsapp_messages` com `media_stored=false`, `media_url not null`, `timestamp` nas últimas 48h.
2. Pra cada, `POST /api/media/ingest-from-url` (auth via API key/JWT) com `{message_id, chat_id, type, timestamp, url}`.
3. O worker (com assinatura corrigida) baixa do CDN e sobe pro Hetzner; marca `media_stored=true` + `media_storage_key`.
4. Medir taxa de sucesso; logar as que falham por CDN expirado.
- **Pré-requisito:** credencial do backend (API key ou JWT). **Custo:** baixo. **Recuperação esperada:** parcial (só CDN válido).

---

## ESCOPO FORA (bugs não-mídia observados no console, pra outro PRD)

- Views ausentes no Supabase: `vw_god_pendencias`, `vw_wa_mentee_weekly_stats`, `vw_alertas_command_center`, RPC `fn_god_alerts` → 404. Quebram dashboard/alertas.
- Erros de template Alpine: `t.comments.length`, `ui.ctxArquivo.name`, `line is not defined`, `ui.descarregoModal.texto` (campos nulos).
- Queries 400: `calls_mentoria` (coluna/filtro inválido), `wa_sessions?id=eq.prelinked`.
- Apify API key não configurada.

---

## CADEIA DE PRs

`#690` render tipo/mídia → `#691` is_from_team inexistente + filtro de tipos → `#692` reusa loadWaMedia → `#693` hotfix frontend em main → `#694` encode S3 (PUT) → `#696` UNSIGNED-PAYLOAD (stream) → `#697` ThreadingHTTPServer → `#700` ts-drift recovery → `#701` recovery resolve UUID.
