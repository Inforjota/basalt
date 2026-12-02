"""Factos vivos: a IA não afirma de cabeça o que tem de ler (r26, FACTOS_VIVOS_v1).

Há factos que mudam todos os dias — o que está em stock, as tarefas abertas, o saldo, a quota. Uma IA que responde de
memória (ou do resumo de uma conversa compactada) diz «não tens TPU» quando ele está na prateleira. A memória do Basalt
não chega para isto: a nota pode estar certa e a IA nem a abrir.

`[factos_vivos]` no basalt.toml lista regras «se a resposta afirma X, no mesmo turno tem de ter lido Y»:

    [[factos_vivos.regra]]
    nome  = "stock"
    afirma = ['\\b(n[ãa]o\\s+(tenho|tens|h[áa])|sem|esgotad[oa])\\b[^.\\n]{0,70}\\bstock\\b']
    leu    = ['gerar_stock', 'vivo--stock']
    ler    = "python3 ~/ferramentas/stock.py --texto"

`basalt guarda-factos` é um hook «Stop» do Claude Code: lê o JSON do hook no stdin, vai ao transcript, junta o texto que
a IA escreveu desde a última mensagem da pessoa e o que as ferramentas leram nesse turno; se uma regra «afirma» bate no
texto e nenhum «leu» bate no que foi lido, devolve {"decision": "block", ...} — a sessão continua e tem de ir ler.
Nunca corre o comando `ler` (só o mostra) e nunca falha fechada: qualquer erro deixa a resposta passar.
"""
from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

TEXTO_MAX = 200_000          # caracteres de resposta analisados (o fim do turno, que é o que a pessoa lê)
LIDO_MAX = 20_000            # por resultado de ferramenta
LINHAS_MAX = 50_000          # linhas do transcript lidas a partir do fim
REGRAS_MAX = 50
PADRAO_MAX = 500             # caracteres por expressão


@dataclass(frozen=True)
class Regra:
    nome: str
    afirma: tuple            # re.Pattern
    leu: tuple               # re.Pattern
    ler: str = ""


def _padroes(v, onde: str, erros: list) -> tuple:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list) or not v:
        erros.append(f"{onde}: tem de ser uma lista de expressões não vazia")
        return ()
    out = []
    for p in v:
        if not isinstance(p, str) or not p.strip():
            erros.append(f"{onde}: expressão vazia ou que não é texto")
            continue
        if len(p) > PADRAO_MAX:
            erros.append(f"{onde}: expressão com mais de {PADRAO_MAX} caracteres")
            continue
        try:
            out.append(re.compile(p, re.I))
        except re.error as e:
            erros.append(f"{onde}: expressão inválida {p!r} ({e})")
    return tuple(out)


def regras_de(toml: dict) -> tuple[list[Regra], list[str]]:
    """As regras válidas de `[factos_vivos]` e a lista de erros (uma regra com erro fica de fora; as outras valem)."""
    sec = toml.get("factos_vivos") or {}
    if not isinstance(sec, dict):
        return [], ["[factos_vivos] tem de ser uma secção"]
    brutas = sec.get("regra") or []
    if not isinstance(brutas, list):
        return [], ["[factos_vivos]: as regras escrevem-se [[factos_vivos.regra]]"]
    regras, erros = [], []
    if len(brutas) > REGRAS_MAX:
        erros.append(f"[factos_vivos]: mais de {REGRAS_MAX} regras; só as primeiras {REGRAS_MAX} valem")
    for i, r in enumerate(brutas[:REGRAS_MAX], 1):
        if not isinstance(r, dict):
            erros.append(f"[factos_vivos] regra {i}: não é uma tabela")
            continue
        nome = str(r.get("nome") or f"regra {i}")
        e0 = len(erros)
        afirma = _padroes(r.get("afirma"), f"[factos_vivos] {nome}.afirma", erros)
        leu = _padroes(r.get("leu"), f"[factos_vivos] {nome}.leu", erros)
        ler = r.get("ler", "")
        if not isinstance(ler, str):
            erros.append(f"[factos_vivos] {nome}.ler: tem de ser texto")
        if len(erros) == e0:
            regras.append(Regra(nome, afirma, leu, ler))
    return regras, erros


def regras_do_ficheiro(caminho: Path | None) -> tuple[list[Regra], list[str]]:
    if not caminho:
        return [], []
    try:
        t = tomllib.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        return [], [f"{caminho}: {e}"]
    return regras_de(t)


def _turno(caminho: str) -> tuple[str, list[str]]:
    """(texto da IA, o que as ferramentas leram) desde a última mensagem escrita pela pessoa."""
    with open(caminho, encoding="utf-8", errors="replace") as f:
        linhas = f.readlines()[-LINHAS_MAX:]
    regs = []
    for l in linhas:
        try:
            d = json.loads(l)
        except ValueError:
            continue
        if isinstance(d, dict):
            regs.append(d)
    inicio = -1
    for i, d in enumerate(regs):
        m = d.get("message")
        if d.get("type") == "user" and isinstance(m, dict):
            c = m.get("content")
            # a pessoa escreveu: texto simples, ou blocos de texto sem nenhum tool_result
            if isinstance(c, str) or (isinstance(c, list) and c and not any(
                    isinstance(b, dict) and b.get("type") == "tool_result" for b in c)):
                inicio = i
    texto, lido = [], []
    for d in regs[inicio + 1:]:
        m = d.get("message")
        c = m.get("content") if isinstance(m, dict) else None
        if not isinstance(c, list):
            continue
        for b in c:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text" and d.get("type") == "assistant":
                texto.append(str(b.get("text", "")))
            elif t == "tool_use":
                lido.append(json.dumps(b.get("input"), ensure_ascii=False)[:LIDO_MAX])
            elif t == "tool_result":
                lido.append(json.dumps(b.get("content"), ensure_ascii=False)[:LIDO_MAX])
    return "\n".join(texto)[-TEXTO_MAX:], lido


def avaliar(regras: list[Regra], texto: str, lido: list[str]) -> list[Regra]:
    """As regras cuja afirmação aparece no texto sem nada lido que a sustente."""
    falta = []
    for r in regras:
        if any(p.search(texto) for p in r.afirma) and not any(p.search(x) for p in r.leu for x in lido):
            falta.append(r)
    return falta


def decisao(falta: list[Regra]) -> dict | None:
    if not falta:
        return None
    partes = []
    for r in falta:
        partes.append(f"«{r.nome}»" + (f" (lê com: {r.ler})" if r.ler else ""))
    return {"decision": "block",
            "reason": ("basalt guarda-factos: afirmaste um facto vivo sem o ler neste turno — " + "; ".join(partes)
                       + ". Lê a fonte viva, confirma e corrige a resposta se for preciso. Nunca de cabeça.")}


def hook(entrada: str, caminho_config: Path | None) -> str:
    """Corpo do hook Stop: devolve o JSON a imprimir ("" = deixa passar). Nunca levanta excepção."""
    try:
        dados = json.loads(entrada or "{}")
        if not isinstance(dados, dict) or dados.get("stop_hook_active"):
            return ""
        transcript = dados.get("transcript_path")
        if not transcript:
            return ""
        regras, _ = regras_do_ficheiro(caminho_config)
        if not regras:
            return ""
        texto, lido = _turno(transcript)
        d = decisao(avaliar(regras, texto, lido))
        return json.dumps(d, ensure_ascii=False) if d else ""
    except Exception:            # falha aberta: um hook partido nunca prende a sessão
        return ""
