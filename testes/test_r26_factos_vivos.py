"""r26 (FACTOS_VIVOS_v1): `basalt guarda-factos` trava a resposta que afirma um facto vivo sem o ter lido no turno."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from basalt import factos_vivos as fv

RAIZ = Path(__file__).resolve().parent.parent

TOML = r'''
[[factos_vivos.regra]]
nome = "stock"
afirma = ['\b(n[ãa]o\s+(tenho|tens|h[áa])|sem|esgotad[oa])\b[^.\n]{0,70}\bstock\b']
leu = ['gerar_stock', 'vivo--stock']
ler = "python3 stock.py --texto"

[[factos_vivos.regra]]
nome = "tarefas"
afirma = ['\bn[ãa]o h[áa] tarefas\b']
leu = ['"tarefa"']
'''


def _u(texto):
    return {"type": "user", "message": {"role": "user", "content": texto}}


def _a(*blocos):
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocos)}}


def _txt(t):
    return {"type": "text", "text": t}


def _uso(cmd):
    return {"type": "tool_use", "id": "x", "name": "Bash", "input": {"command": cmd}}


def _res(conteudo):
    return {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x", "content": conteudo}]}}


@pytest.fixture
def cfg(tmp_path):
    p = tmp_path / "basalt.toml"
    p.write_text(TOML, encoding="utf-8")
    return p


def _transcript(tmp_path, regs):
    p = tmp_path / "t.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in regs) + "\n", encoding="utf-8")
    return str(p)


def _hook(cfg, transcript, **extra):
    return fv.hook(json.dumps({"transcript_path": transcript, **extra}), cfg)


def test_afirmacao_sem_leitura_bloqueia(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("tenho TPU?"), _a(_txt("Não tenho TPU registado no teu stock."))])
    out = json.loads(_hook(cfg, t))
    assert out["decision"] == "block"
    assert "«stock»" in out["reason"] and "python3 stock.py --texto" in out["reason"]
    assert "tarefas" not in out["reason"]


def test_afirmacao_com_leitura_no_turno_passa(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("tenho TPU?"), _a(_uso("python3 gerar_stock_pdf.py --texto")),
                               _res("PLA 12 · TPU 0"), _a(_txt("Não há TPU em stock (TPU 0)."))])
    assert _hook(cfg, t) == ""


def test_leitura_pelo_resultado_tambem_conta(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("tenho TPU?"), _a(_uso("procurar")), _res("nota vivo--stock-filamento.md: TPU 0"),
                               _a(_txt("Sem TPU no stock."))])
    assert _hook(cfg, t) == ""


def test_leitura_de_um_turno_antigo_nao_conta(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("stock?"), _a(_uso("python3 gerar_stock_pdf.py --texto")), _res("TPU 2"), _a(_txt("Tens TPU.")),
                               _u("e PETG?"), _a(_txt("Não tens PETG em stock."))])
    assert json.loads(_hook(cfg, t))["decision"] == "block"


def test_afirmacao_de_um_turno_antigo_nao_conta(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("stock?"), _a(_txt("Não tenho TPU no stock.")), _u("obrigado"), _a(_txt("De nada."))])
    assert _hook(cfg, t) == ""


def test_pessoa_com_blocos_de_texto_marca_o_inicio_do_turno(tmp_path, cfg):
    pedido = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "e agora?"}]}}
    t = _transcript(tmp_path, [_u("x"), _a(_uso("gerar_stock")), _res("TPU 2"), pedido, _a(_txt("Sem PETG em stock."))])
    assert json.loads(_hook(cfg, t))["decision"] == "block"


def test_resposta_neutra_passa(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("olá"), _a(_txt("O stock é lido pelo gerar_stock_pdf.py."))])
    assert _hook(cfg, t) == ""


def test_stop_hook_active_passa_sempre(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("tpu?"), _a(_txt("Não tenho TPU no stock."))])
    assert _hook(cfg, t, stop_hook_active=True) == ""


def test_sem_config_ou_sem_regras_passa(tmp_path):
    t = _transcript(tmp_path, [_u("tpu?"), _a(_txt("Não tenho TPU no stock."))])
    assert fv.hook(json.dumps({"transcript_path": t}), None) == ""
    vazio = tmp_path / "v.toml"
    vazio.write_text("[basalt]\nporta = 8121\n", encoding="utf-8")
    assert fv.hook(json.dumps({"transcript_path": t}), vazio) == ""


@pytest.mark.parametrize("entrada", ["", "não é json", "[]", json.dumps({"transcript_path": "/nao/existe.jsonl"})])
def test_falha_aberta(cfg, entrada):
    assert fv.hook(entrada, cfg) == ""


def test_transcript_com_linhas_estragadas(tmp_path, cfg):
    p = tmp_path / "t.jsonl"
    p.write_text("lixo\n" + json.dumps(_u("tpu?")) + "\n{meio\n" + json.dumps(_a(_txt("Não tenho TPU no stock."))) + "\n",
                 encoding="utf-8")
    assert json.loads(_hook(cfg, str(p)))["decision"] == "block"


def test_regra_invalida_fica_de_fora_e_as_outras_valem():
    regras, erros = fv.regras_de({"factos_vivos": {"regra": [
        {"nome": "partida", "afirma": ["(sem fecho"], "leu": ["x"]},
        {"nome": "sem_leu", "afirma": ["x"]},
        {"nome": "boa", "afirma": ["y"], "leu": "z"},
    ]}})
    assert [r.nome for r in regras] == ["boa"]
    assert any("partida" in e for e in erros) and any("sem_leu" in e for e in erros)


def test_seccao_mal_escrita_nao_rebenta():
    assert fv.regras_de({"factos_vivos": "x"})[0] == []
    assert fv.regras_de({"factos_vivos": {"regra": {"nome": "a"}}})[0] == []
    assert fv.regras_de({})[0] == [] and fv.regras_de({})[1] == []


def _cli(*args, entrada="", amb=None):
    env = {k: v for k, v in os.environ.items() if k != "BASALT_CONFIG"}
    env.update({"PYTHONPATH": str(RAIZ), **(amb or {})})
    return subprocess.run([sys.executable, "-m", "basalt", *args], input=entrada, capture_output=True, text=True, env=env,
                          timeout=60, cwd=str(RAIZ))


def test_cli_hook_bloqueia_e_deixa_passar(tmp_path, cfg):
    t = _transcript(tmp_path, [_u("tpu?"), _a(_txt("Não tenho TPU no stock."))])
    r = _cli("--config", str(cfg), "guarda-factos", entrada=json.dumps({"transcript_path": t}))
    assert r.returncode == 0 and json.loads(r.stdout)["decision"] == "block"
    t2 = _transcript(tmp_path, [_u("olá"), _a(_txt("Olá."))])
    r = _cli("--config", str(cfg), "guarda-factos", entrada=json.dumps({"transcript_path": t2}))
    assert r.returncode == 0 and r.stdout == ""


def test_cli_hook_com_config_inexistente_passa(tmp_path):
    t = _transcript(tmp_path, [_u("tpu?"), _a(_txt("Não tenho TPU no stock."))])
    r = _cli("--config", str(tmp_path / "nao.toml"), "guarda-factos", entrada=json.dumps({"transcript_path": t}))
    assert r.returncode == 0 and r.stdout == ""


def test_cli_verificar(tmp_path, cfg):
    r = _cli("--config", str(cfg), "guarda-factos", "--verificar")
    assert r.returncode == 0 and "✓ stock" in r.stdout and "✓ tarefas" in r.stdout
    mau = tmp_path / "mau.toml"
    mau.write_text("[[factos_vivos.regra]]\nnome='x'\nafirma=['(']\nleu=['y']\n", encoding="utf-8")
    r = _cli("--config", str(mau), "guarda-factos", "--verificar")
    assert r.returncode == 1 and "✗" in r.stdout
