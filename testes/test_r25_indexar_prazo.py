"""Ronda 25 — o tempo e o resultado dos embeddings: prazo TOTAL (do lote e da pergunta) e índice incompleto sempre assinalado.

Antes:
  · o lote da noite só tinha tempo POR TENTATIVA. Um fornecedor lento nos textos compridos (2 esperas de 120 s e depois o texto
    curto responde) gastava 240 s por pedaço: 8 pedaços = 1920 s, para lá dos 1800 s de quem espera pela reindexação. E depois
    de essa reindexação esgotar o tempo, o `arrumar --auto` recomeçava-a no mesmo processo, sem prazo nenhum;
  · a pergunta esperava «20 s por tentativa», mas uma resposta estragada (não é JSON) passava por 9 tentativas: 171 s antes de
    cair para as palavras, com a procura da página a ser morta aos 60 s;
  · um fornecedor que RESPONDE com erro a todos os pedaços (HTTP 500, chave recusada) deixava o índice como estava e o
    `basalt indexar` / `basalt arrumar --auto` saíam com 0 — o cron e o timer viam sucesso.

Agora: um prazo total num relógio que não anda para trás (sig.Orcamento), o resto do lote fica para a corrida seguinte com o que
se fez já gravado, e qualquer pedaço por actualizar chega ao código de saída (3).

O tempo do fornecedor é CONTADO (o relógio dos testes é a soma do que ele «esperou»), não esperado de verdade.
"""
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from basalt import __main__ as cli
from basalt import arrumar, auto_arrumar, categorias, ia, sig
from test_r22_emb_sem_resposta import IABoa, nota

COMPRIDO = "texto comprido " * 100          # 1500 caracteres: passa do «curto» (600)


class Fornecedor:
    """fornecedor de embeddings contado. Modos:
      lento_curto_bom   textos compridos esgotam o tempo; o curto responde logo
      lento_curto_erro  textos compridos esgotam o tempo; o curto responde HTTP 500
      estragado         responde 1 s antes do fim do tempo, e a resposta não é JSON
      http500 · http401 responde logo, com erro
      mudo              nunca responde
      um_estragado      só recusa os textos que tenham a palavra ESTRAGADO"""
    embeddings_activos = True
    chat_activo = False
    cfg = SimpleNamespace(tempo_limite=120, embeddings_modelo="nomic-embed-text")

    def __init__(self, modo):
        self.modo, self.chamadas, self.segundos = modo, [], 0

    def embeddings(self, textos, tempo=None):
        t = tempo or self.cfg.tempo_limite
        self.chamadas.append((len(textos[0]), t))
        if self.modo == "estragado":
            self.segundos += max(t - 1, 0)
            raise ia.IAIndisponivel("resposta não é JSON")
        if self.modo == "http500":
            raise ia.IAIndisponivel("HTTP 500")
        if self.modo == "http401":
            raise ia.IAIndisponivel("HTTP 401")
        if self.modo == "um_estragado":
            if "ESTRAGADO" in textos[0]:
                raise ia.IAIndisponivel("HTTP 401")
            return [[1., 0., 0.]]
        if self.modo == "mudo" or len(textos[0]) > 700:
            self.segundos += t
            raise ia.IASemResposta("sem resposta: timed out")
        if self.modo == "lento_curto_erro":
            raise ia.IAIndisponivel("HTTP 500")
        return [[1., 0., 0.]]


@pytest.fixture(autouse=True)
def _repor_ia():
    yield
    ia.definir(None)


def _forn(monkeypatch, modo):
    """o fornecedor contado, com o relógio do sig ligado ao que ele já «esperou»."""
    f = Fornecedor(modo)
    ia.definir(f)
    monkeypatch.setattr(sig, "_relogio", lambda: f.segundos, raising=False)
    return f


def _oito_compridos(monkeypatch):
    monkeypatch.setattr(sig, "fontes", lambda: [("nota", f"n{i}#0", f"n{i}", COMPRIDO) for i in range(8)])


def _n_indice():
    return sig.db().execute("SELECT count(*) FROM pedaco WHERE length(vec) > 0").fetchone()[0]


def _cli(monkeypatch, memoria, cmd):
    """a CLI neste processo, sobre o espaço do teste; devolve o código de saída."""
    monkeypatch.setattr(cli, "_cfg", lambda a: SimpleNamespace(entrada=SimpleNamespace(automatica=False)))
    monkeypatch.setattr(cli, "_espacos", lambda cfg, a: [memoria.esp])
    monkeypatch.setattr(categorias, "main", lambda *a, **k: None)
    monkeypatch.setattr(arrumar, "relatorio", lambda *a, **k: None)
    try:
        cli.main(cmd)
    except SystemExit as e:
        return e.code if e.code is not None else 0
    return 0


# ───────────────────────── o prazo total do lote ─────────────────────────
@pytest.mark.parametrize("modo,feitos", [("lento_curto_bom", 7), ("lento_curto_erro", 0)])
def test_indexar_com_prazo_para_a_tempo_grava_o_que_fez_e_sai_com_3(memoria, monkeypatch, capsys, modo, feitos):
    """8 pedaços a 240 s cada eram 1920 s. Com `--prazo 1700` (o que a reindexação da noite passa a pedir) a corrida pára aos
    1700 s, o que já tinha vector fica gravado e o código de saída diz que ficou trabalho por fazer."""
    f = _forn(monkeypatch, modo); _oito_compridos(monkeypatch)
    rc = 0
    try:
        sig._comando(["indexar", "--prazo", "1700"])
    except SystemExit as e:
        rc = e.code
    assert f.segundos <= 1700, f"a corrida esperou {f.segundos} s pelo fornecedor com um prazo de 1700 s"
    assert rc == 3, f"saiu com {rc!r}: o lote ficou a meio e quem o correu via sucesso"
    assert _n_indice() == feitos
    err = capsys.readouterr().err
    assert "prazo" in err and "ficou a meio" in err, err


def test_sem_prazo_a_corrida_vai_ate_ao_fim(memoria, monkeypatch):
    """controlo: sem prazo (a primeira indexação de uma memória grande) não se corta nada — os 8 pedaços ficam feitos."""
    f = _forn(monkeypatch, "lento_curto_bom"); _oito_compridos(monkeypatch)
    assert sig._comando(["indexar"]) is None
    assert _n_indice() == 8 and f.segundos == 1920 and len(f.chamadas) == 24


def test_prazo_que_chega_nao_muda_nada(memoria, monkeypatch):
    """controlo: com tempo de sobra o resultado é o mesmo de sempre e o fornecedor nem ouve falar do prazo."""
    f = _forn(monkeypatch, "lento_curto_bom"); _oito_compridos(monkeypatch)
    assert sig._comando(["indexar", "--prazo", "5000"]) is None
    assert _n_indice() == 8 and {t for _, t in f.chamadas} == {120}


@pytest.mark.parametrize("mau", ["0", "-5", "abc", "nan", "inf", None])
def test_prazo_invalido_e_recusado(memoria, monkeypatch, mau):
    f = _forn(monkeypatch, "lento_curto_bom"); _oito_compridos(monkeypatch)
    with pytest.raises(SystemExit) as e:
        sig._comando(["indexar", "--prazo"] + ([mau] if mau is not None else []))
    assert e.value.code not in (0, None, 3) and not f.chamadas
    if mau is not None:
        assert _cli(monkeypatch, memoria, ["indexar", "--prazo", mau]) == 2 and not f.chamadas


def test_a_espera_cortada_pelo_prazo_nao_conta_como_fornecedor_mudo(memoria, monkeypatch):
    """a última tentativa só esperou o que restava do prazo: o que parou a corrida foi o prazo, não o silêncio do fornecedor."""
    _forn(monkeypatch, "lento_curto_bom"); _oito_compridos(monkeypatch)
    r = sig.indexar(prazo=1700)
    assert r and r.prazo == 1700 and r.mudo is None and r.resto == 1 and not r.erros


def test_reindexacao_da_noite_da_ao_filho_um_prazo_menor_que_o_dela(memoria, monkeypatch):
    """o filho tem de acabar sozinho (e gravar) antes de o pai o matar: morto a meio, o que não estava gravado repetia-se."""
    visto = {}

    def correr(args, **kw):
        visto["args"], visto["timeout"] = list(args), kw["timeout"]
        return SimpleNamespace(returncode=0, stderr=b"", stdout=b"")
    monkeypatch.setattr(subprocess, "run", correr)
    assert auto_arrumar._reindexar() == ""
    assert "--prazo" in visto["args"], f"a reindexação corre sem prazo próprio: {visto['args'][1:]}"
    assert 0 < float(visto["args"][visto["args"].index("--prazo") + 1]) < visto["timeout"]


def test_arrumar_auto_nao_recomeca_a_reindexacao_que_ja_esgotou_o_tempo(memoria, monkeypatch, capsys):
    """a reindexação do auto-arrumar não acabou em 1800 s → o aviso chega ao código de saída, mas o mesmo processo não a
    recomeça (eram mais 1920 s, sem prazo, depois dos 1800 já gastos)."""
    f = _forn(monkeypatch, "lento_curto_bom"); f.chat_activo = True; _oito_compridos(monkeypatch)

    def correr(args, **kw):
        raise subprocess.TimeoutExpired(args, kw["timeout"])
    monkeypatch.setattr(subprocess, "run", correr)
    monkeypatch.setattr(auto_arrumar, "_correr", lambda: auto_arrumar._reindexar())
    rc = _cli(monkeypatch, memoria, ["arrumar", "--auto"])
    assert not f.chamadas, f"recomeçou a indexação no mesmo processo: {len(f.chamadas)} pedidos, {f.segundos} s"
    assert rc == 3
    assert "reindexação" in capsys.readouterr().err


def test_arrumar_auto_indexa_aqui_se_a_reindexacao_nem_arrancou(memoria, monkeypatch, capsys):
    """controlo: se o processo da reindexação nem chegou a arrancar, não se gastou tempo nenhum — a indexação faz-se aqui."""
    f = IABoa(); f.chat_activo = True; ia.definir(f)
    nota(memoria, "barcos", "Os barcos do porto precisam de manutenção.")

    def correr(args, **kw):
        raise OSError("sem memória para o processo")
    monkeypatch.setattr(subprocess, "run", correr)
    monkeypatch.setattr(auto_arrumar, "_correr", lambda: auto_arrumar._reindexar())
    assert _cli(monkeypatch, memoria, ["arrumar", "--auto"]) == 3       # o aviso continua a chegar ao código de saída
    assert _n_indice() == 1


def test_arrumar_auto_sem_nada_para_unir_indexa_com_prazo(memoria, monkeypatch):
    """quando o auto-arrumar não reindexou (não mudou nada), a indexação do fim da noite corre aqui — com o prazo do lote."""
    f = _forn(monkeypatch, "lento_curto_bom"); _oito_compridos(monkeypatch)
    rc = _cli(monkeypatch, memoria, ["arrumar", "--auto"])
    assert f.segundos <= 1800, f"a indexação do fim da noite esperou {f.segundos} s pelo fornecedor"
    assert rc == 3 and _n_indice() == 7


def test_arrumar_auto_com_reindexacao_boa_continua_a_indexar_no_fim(memoria, monkeypatch):
    """controlo: a reindexação do auto-arrumar correu bem → a passagem do fim continua a fazer-se (apanha a Entrada dessa noite)."""
    f = IABoa(); f.chat_activo = True; ia.definir(f)
    nota(memoria, "barcos", "Os barcos do porto precisam de manutenção.")
    monkeypatch.setattr(auto_arrumar, "_correr", lambda: None)
    assert _cli(monkeypatch, memoria, ["arrumar", "--auto"]) == 0
    assert _n_indice() == 1


class _Espia:
    """a ligação à base, a contar as gravações."""

    def __init__(self, c):
        self._c, self.gravacoes = c, 0

    def commit(self):
        self.gravacoes += 1
        return self._c.commit()

    def __getattr__(self, nome):
        return getattr(self._c, nome)


def test_fornecedor_lento_grava_de_minuto_a_minuto(memoria, monkeypatch):
    """com 240 s por pedaço, «gravar de 25 em 25» era gravar só no fim: uma corrida morta antes disso perdia tudo o que fez."""
    _forn(monkeypatch, "lento_curto_bom"); _oito_compridos(monkeypatch)
    espia = _Espia(sig.db())
    monkeypatch.setattr(sig, "db", lambda: espia)
    sig.indexar()
    assert espia.gravacoes >= 8, f"{espia.gravacoes} gravação(ões) em 8 pedaços de 240 s"


# ───────────────────────── o prazo total da pergunta ─────────────────────────
LINHAS = [("nota", "barcos#0", "barcos", "barcos no porto", b"")]


def test_pergunta_com_respostas_estragadas_cai_para_as_palavras_dentro_do_prazo(monkeypatch):
    """eram 9 tentativas × 19 s = 171 s; a procura da página é morta aos 60 s e nunca chegava às palavras."""
    f = _forn(monkeypatch, "estragado")
    pontos, por_significado = sig._pontuar("barcos", LINHAS)
    assert not por_significado and pontos[0] > 0
    assert f.chamadas, "nem tentou os embeddings"
    assert f.segundos <= 40, f"esperou {f.segundos} s pelo fornecedor antes de procurar por palavras"


def test_pergunta_com_fornecedor_mudo_continua_nas_duas_tentativas(monkeypatch):
    """controlo: o caso que já estava certo (silêncio total) fica igual — 2 tentativas de 20 s."""
    f = _forn(monkeypatch, "mudo")
    _, por_significado = sig._pontuar("barcos", LINHAS)
    assert not por_significado and f.chamadas == [(len("search_query: barcos"), 20)] * 2 and f.segundos == 40


def test_pergunta_com_fornecedor_bom_nao_muda(monkeypatch):
    """controlo: com resposta, um pedido de 20 s e a procura é por significado."""
    f = _forn(monkeypatch, "lento_curto_bom")
    pontos, por_significado = sig._pontuar("barcos", [("nota", "barcos#0", "barcos", "barcos no porto",
                                                      sig.embed("barcos no porto").tobytes())])
    assert por_significado and pontos[0] > 0.99 and f.chamadas[-1][1] == 20


def test_aviso_de_nota_parecida_tem_um_prazo_para_os_pedacos_todos(memoria, monkeypatch):
    """o aviso «já tens uma nota assim» embebe até 4 pedaços dentro do servidor: cada um tinha as suas 9 tentativas."""
    from basalt import web
    f = _forn(monkeypatch, "estragado")
    texto = "\n\n".join(f"Parágrafo {i} sobre os barcos do porto e as velas novas. " * 12 for i in range(6))
    assert len(sig._partir(texto)) >= 4
    assert web.parecidas_texto("nota_nova", texto) == {"parecidas": []}
    assert f.chamadas, "nem tentou os embeddings (o teste não está a provar nada)"
    assert f.segundos <= 40, f"um fio do servidor ficou {f.segundos} s à espera do fornecedor"


def test_pergunta_com_o_cliente_verdadeiro_chega_as_palavras_antes_de_ser_morta():
    """o mesmo com o cliente de IA verdadeiro e um transporte falso, noutro processo, à escala 1:40: tentativa de 0,5 s,
    resposta estragada ao fim de 0,4 s, e quem espera mata o processo aos 3 s (a página: 20 s, 16 s e 60 s… com folga).
    Antes eram 9 × 0,4 = 3,6 s: morria sem chegar às palavras."""
    codigo = '''
import io, time
from basalt import ia, sig
from basalt.config import IAConfig
def abrir(req, timeout):
    if timeout < 0.4:
        time.sleep(timeout); raise TimeoutError("timed out")
    time.sleep(0.4)
    return io.BytesIO(b"isto nao e JSON")
ia._abrir = abrir
ia.definir(ia.IA(IAConfig(embeddings_fornecedor="ollama", embeddings_modelo="nomic-embed-text",
                          embeddings_url="http://falso.invalid", tempo_limite=120)))
sig.TEMPO_PERGUNTA = 0.5
print("PRONTO", flush=True)
pontos, sem = sig._pontuar("barcos", [("nota", "barcos#0", "barcos", "barcos no porto", b"")])
print("PALAVRAS", pontos, sem, flush=True)
'''
    p = subprocess.Popen([sys.executable, "-c", codigo], cwd=Path(__file__).resolve().parents[1],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "PRONTO", p.stderr.read()
        try:
            out, _ = p.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            out = ""
    finally:
        p.kill(); p.communicate()
    assert "PALAVRAS" in out and "False" in out, "o processo foi morto antes de procurar por palavras"


# ───────────────────────── o índice incompleto chega ao código de saída ─────────────────────────
@pytest.mark.parametrize("cmd", [["indexar"], ["arrumar", "--auto"]])
@pytest.mark.parametrize("modo", ["http500", "http401", "estragado"])
def test_fornecedor_que_responde_com_erro_sai_com_3(memoria, monkeypatch, capsys, cmd, modo):
    nota(memoria, "barcos", "barcos no porto")
    _forn(monkeypatch, modo)
    rc = _cli(monkeypatch, memoria, cmd)
    assert _n_indice() == 0
    assert rc == 3, f"`basalt {' '.join(cmd)}` saiu com {rc!r} sem ter indexado um único pedaço"
    err = capsys.readouterr().err
    assert "respondeu com erro" in err and "1 pedaço(s) por actualizar" in err, err


def test_modulo_sig_indexar_com_erro_do_fornecedor_sai_com_3(memoria, monkeypatch, capsys):
    """é o que a reindexação do auto-arrumar corre: só vê a falha pelo código de saída."""
    nota(memoria, "barcos", "barcos no porto")
    _forn(monkeypatch, "http500")
    rc = 0
    try:
        sig._comando(["indexar"])
    except SystemExit as e:
        rc = e.code
    assert rc == 3, f"saiu com {rc!r}"
    assert "respondeu com erro" in capsys.readouterr().err


def test_um_pedaco_recusado_nao_para_os_outros_mas_chega_ao_codigo_de_saida(memoria, monkeypatch):
    """um erro de um só pedaço não pára a corrida (como antes) — e também já não passa por sucesso."""
    nota(memoria, "a-estragada", "Esta nota faz o fornecedor responder ESTRAGADO.")
    nota(memoria, "b-boa", "Os barcos do porto precisam de manutenção.")
    _forn(monkeypatch, "um_estragado")
    r = sig.indexar()
    com_vector = {ref for ref, in sig.db().execute("SELECT ref FROM pedaco WHERE length(vec) > 0")}
    assert com_vector == {"b-boa#0"}
    assert r and not r.mudo and not r.prazo and [ref for ref, _ in r.erros] == ["a-estragada#0"]
    rc = _cli(monkeypatch, memoria, ["indexar"])
    assert rc == 3


@pytest.mark.parametrize("cmd", [["indexar"], ["arrumar", "--auto"]])
def test_fornecedor_mudo_continua_a_sair_com_3(memoria, monkeypatch, capsys, cmd):
    """controlo: o que a ronda 22 já assinalava."""
    nota(memoria, "barcos", "barcos no porto")
    _forn(monkeypatch, "mudo")
    assert _cli(monkeypatch, memoria, cmd) == 3
    assert "não respondeu" in capsys.readouterr().err


@pytest.mark.parametrize("cmd", [["indexar"], ["arrumar", "--auto"]])
def test_fornecedor_bom_continua_a_sair_com_0(memoria, monkeypatch, cmd):
    """controlo: índice em dia → 0, e o resultado da corrida vale falso."""
    nota(memoria, "barcos", "barcos no porto")
    f = IABoa(); f.chat_activo = False; ia.definir(f)
    assert _cli(monkeypatch, memoria, cmd) == 0
    assert _n_indice() == 1
    assert not sig.indexar()


def test_cli_indexar_aceita_prazo(memoria, monkeypatch):
    f = _forn(monkeypatch, "lento_curto_bom"); _oito_compridos(monkeypatch)
    assert _cli(monkeypatch, memoria, ["indexar", "--prazo", "1700"]) == 3
    assert f.segundos <= 1700 and _n_indice() == 7
