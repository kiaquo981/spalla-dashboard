#!/usr/bin/env python3
"""
Patch v34 → v35: adiciona pendencia_tipo + prazo_estimado_dias.

Edits 2 nodes:
  1. "Classificar e Enriquecer Completo": injeta 2 blocos JS antes de
     `const registro =` e adiciona 3 props no objeto registro.
  2. "Salvar Interação": adiciona 3 fields no fieldsUi.fieldValues.

Idempotente: detecta marcador `__PATCH_v35_PENDENCIA_TIPO__` e pula se já
presente.
"""
import json
import sys
from pathlib import Path

SRC = Path("/Users/kaiquerodrigues/Downloads/case/spalla/whatsapp-integration/Sistema de Gestão de Whatsapp - Scraper v34.json")
DST = Path("/Users/kaiquerodrigues/Downloads/case/spalla/whatsapp-integration/Sistema de Gestão de Whatsapp - Scraper v35.json")

PATCH_MARKER = "__PATCH_v35_PENDENCIA_TIPO__"

BLOCO_A = '''
// ────────────────────────────────────────────────────────────────
// __PATCH_v35_PENDENCIA_TIPO__ — não remover este marcador
// Taxonomia de pendência (PRD-FILTROS-PENDENCIAS-COMBINADOS-2026-05-13).
// Cruza indicadores existentes + eh_equipe pra distinguir:
//   - duvida            : mentee perguntou
//   - solicitacao_mentee: mentee pediu material/call
//   - bloqueio          : mentee travado
//   - compromisso_equipe: equipe prometeu fazer/enviar algo
//   - cobranca_mentee   : equipe pediu algo do mentee
// ────────────────────────────────────────────────────────────────

// Regex adicional pra compromisso da equipe — formas que `planejou_acao`
// do classifier original não cobre. Não mexer na regex original pra não
// afetar tipo_interacao='direcao'.
// Verbos: mandar, enviar, passar, trazer, preparar, fazer
// Construções: "vou X", "posso X", "te X", "vou te X", "posso te X",
//              "já te X", "fica de", "combinado"
const VERBO_COMPROMISSO = '(?:mandar|mando|enviar|envio|passar|passo|trazer|trago|preparar|preparo|fazer|faço|finalizar|finalizo|terminar|termino|entregar|entrego)';
const re_compromisso_equipe = new RegExp(
  '(?:vou|posso|já)\\\\s+(?:te\\\\s+)?' + VERBO_COMPROMISSO + '|' +
  'te\\\\s+' + VERBO_COMPROMISSO + '|' +
  'fica\\\\s+de|fica\\\\s+comigo|combinad[oa]', 'i'
);
const compromiso_extra = re_compromisso_equipe.test(txtLower);

let pendencia_tipo = null;
if (classificacao.eh_equipe) {
  // Equipe escrevendo: compromisso NÃO depende de requer_resposta
  // (compromisso = equipe vai fazer algo, sem exigir resposta do mentee).
  if (classificacao.indicadores.planejou_acao || compromiso_extra) {
    pendencia_tipo = 'compromisso_equipe';
  } else if ((classificacao.requer_resposta || classificacao.requer_acao_equipe)
             && (classificacao.indicadores.pediu_material || classificacao.indicadores.pediu_call)) {
    pendencia_tipo = 'cobranca_mentee';
  }
} else {
  // Mentee escrevendo: precisa exigir resposta/ação pra contar como pendência
  if (classificacao.requer_resposta || classificacao.requer_acao_equipe) {
    if (classificacao.indicadores.mencionou_dificuldade || classificacao.indicadores.demonstrou_travamento) {
      pendencia_tipo = 'bloqueio';
    } else if (classificacao.indicadores.pediu_material || classificacao.indicadores.pediu_call) {
      pendencia_tipo = 'solicitacao_mentee';
    } else if (classificacao.eh_pergunta_real) {
      pendencia_tipo = 'duvida';
    }
  }
}
classificacao.pendencia_tipo = pendencia_tipo;

// ────────────────────────────────────────────────────────────────
// Extração de prazo. Funciona em qualquer mensagem (não só pendência).
// Retorna número de dias até o prazo declarado, ou null se não detectar.
// ────────────────────────────────────────────────────────────────
function extrairPrazoDias(texto) {
  const t = (texto || '').toLowerCase();
  // NOTA: usamos lookaround com \\p{L} + flag /u/ porque \\b em JS é
  // ASCII-only e não casa palavras com acento ("amanhã" tem ã no fim,
  // \\bamanhã\\b retorna false).
  if (/(?<!\\p{L})(agora|já|hoje ainda|imediatamente|urgente)(?!\\p{L})/u.test(t)) return 0;
  if (/(?<!\\p{L})(hoje)(?!\\p{L})/u.test(t)) return 0;
  if (/(?<!\\p{L})(depois de amanhã|depois de amanha)(?!\\p{L})/u.test(t)) return 2;
  if (/(?<!\\p{L})(amanhã|amanha)(?!\\p{L})/u.test(t)) return 1;
  let m = t.match(/(?<!\\p{L})em\\s+(\\d+)\\s+(dia|dias|hora|horas|semana|semanas)(?!\\p{L})/u);
  if (m) {
    const n = parseInt(m[1]);
    if (m[2].startsWith('semana')) return n * 7;
    if (m[2].startsWith('hora')) return 0;
    return n;
  }
  m = t.match(/(?<!\\p{L})daqui\\s+a?\\s*(\\d+)\\s+(dia|dias|semana|semanas)(?!\\p{L})/u);
  if (m) {
    const n = parseInt(m[1]);
    return m[2].startsWith('semana') ? n * 7 : n;
  }
  const diasSem = {
    domingo: 0, segunda: 1, 'terça': 2, terca: 2, quarta: 3,
    quinta: 4, sexta: 5, 'sábado': 6, sabado: 6,
    seg: 1, ter: 2, qua: 3, qui: 4, sex: 5, sab: 6, dom: 0
  };
  m = t.match(/(?<!\\p{L})(?:até|ate|na|próxima|proxima|essa|nessa)\\s+(domingo|segunda|terça|terca|quarta|quinta|sexta|sábado|sabado|seg|ter|qua|qui|sex|sab|dom)(?!\\p{L})/u);
  if (m) {
    const alvo = diasSem[m[1]];
    const hoje = new Date().getDay();
    let delta = alvo - hoje;
    if (delta <= 0) delta += 7;
    return delta;
  }
  if (/(?<!\\p{L})(essa semana|esta semana|nesta semana)(?!\\p{L})/u.test(t)) return 5;
  if (/(?<!\\p{L})(semana que vem|próxima semana|proxima semana)(?!\\p{L})/u.test(t)) return 10;
  if (/(?<!\\p{L})(esse mês|este mês|esse mes|este mes)(?!\\p{L})/u.test(t)) return 20;
  return null;
}
classificacao.prazo_estimado_dias = extrairPrazoDias(content);

'''

# Adicionar 3 propriedades ao objeto registro
REGISTRO_PATCH = """  classification: JSON.stringify(classificacao),
  // __PATCH_v35_PENDENCIA_TIPO__ — não remover
  pendencia_tipo: classificacao.pendencia_tipo,
  prazo_estimado_dias: classificacao.prazo_estimado_dias,
  pendencia_origem: classificacao.pendencia_tipo ? 'v34_regex' : null
"""


def patch_classifier_node(node):
    code = node["parameters"]["jsCode"]
    if PATCH_MARKER in code:
        print(f"  [SKIP] node {node['name']!r} já tem marcador — não re-patch")
        return False

    # 1. Inserir BLOCO A+B antes de `const registro = {`
    anchor = "const registro = {"
    if anchor not in code:
        raise RuntimeError(f"Anchor `const registro = {{` não encontrado no node {node['name']!r}")
    code = code.replace(anchor, BLOCO_A + anchor, 1)

    # 2. Adicionar props ao objeto registro (antes do fechamento `};`)
    # Localizar a linha `classification: JSON.stringify(classificacao)` que é a última prop antes de `}`
    old = "  classification: JSON.stringify(classificacao)"
    if old not in code:
        raise RuntimeError(f"Anchor `classification:` não encontrado no node {node['name']!r}")
    code = code.replace(old, REGISTRO_PATCH.rstrip(), 1)

    node["parameters"]["jsCode"] = code
    return True


def patch_save_node(node):
    fields = node["parameters"]["fieldsUi"]["fieldValues"]
    existing_ids = {f["fieldId"] for f in fields}

    new_fields = [
        {"fieldId": "pendencia_tipo", "fieldValue": "={{ $json.pendencia_tipo }}"},
        {"fieldId": "prazo_estimado_dias", "fieldValue": "={{ $json.prazo_estimado_dias }}"},
        {"fieldId": "pendencia_origem", "fieldValue": "={{ $json.pendencia_origem }}"},
    ]

    added = []
    for f in new_fields:
        if f["fieldId"] in existing_ids:
            print(f"  [SKIP] field {f['fieldId']} já existe — não duplicar")
            continue
        fields.append(f)
        added.append(f["fieldId"])

    if added:
        print(f"  [OK] adicionados: {', '.join(added)}")
        return True
    return False


def main():
    with SRC.open("r", encoding="utf-8") as f:
        wf = json.load(f)

    classifier_patched = False
    save_patched = False

    for node in wf["nodes"]:
        if node["name"] == "Classificar e Enriquecer Completo":
            print(f"[PATCH] node: {node['name']}")
            classifier_patched = patch_classifier_node(node)
        elif node["name"] == "Salvar Interação":
            print(f"[PATCH] node: {node['name']}")
            save_patched = patch_save_node(node)

    if not (classifier_patched or save_patched):
        print("\nNenhuma mudança aplicada — workflow possivelmente já patched.")
        return 1

    # Renomear o workflow pra v35
    if "name" in wf and "v34" in wf["name"]:
        wf["name"] = wf["name"].replace("v34", "v35")
        print(f"\n[OK] workflow renomeado pra: {wf['name']}")

    # Save
    with DST.open("w", encoding="utf-8") as f:
        json.dump(wf, f, indent=2, ensure_ascii=False)

    print(f"\n[OK] v35 salvo em: {DST}")
    print(f"     tamanho: {DST.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
