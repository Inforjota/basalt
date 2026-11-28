"""ronda 25 (a conta a mudar fica escrita na base): `basalt utilizador senha`/`novo`/`apagar` corre noutro processo que o servidor.
Revoga as ligações das IAs da conta, troca o basalt.toml e revoga outra vez. A ligação que nascesse entre a primeira revogação e
a troca só caía se a SEGUNDA revogação corresse bem: com a base ocupada (ou o comando interrompido) ficava viva, o comando dizia
«guardada» e saía com 0 — e, com o basalt.toml antigo reposto antes de o servidor reler, essa ligação valia.

Agora a primeira revogação deixa na base, na mesma transacção, a marca «esta conta está a mudar»: enquanto lá estiver nada nasce
nem vale para esse e-mail (também depois de um reinício); quem a tira revoga tudo outra vez na mesma transacção; e o comando que
não a consegue tirar sai com código diferente de zero e diz o que ficou por fazer."""
import sqlite3
import threading

import pytest

from basalt import __main__ as cli, auth, config, oauth
from test_oauth import ANA, RUI, _toml

OUTRA = "outra " + "senha " + "comprida"
MARCA = "a_mudar:"


@pytest.fixture
def casa(tmp_path, monkeypatch):
    """um basalt.toml com a Ana (admin) e o Rui, e a base das ligações já criada pelo «servidor» (um OAuth neste processo)."""
    monkeypatch.delenv("BASALT_DADOS", raising=False)
    toml = tmp_path / "basalt.toml"
    dados = tmp_path / "dados"
    toml.write_text(_toml(dados, 8101, "http://127.0.0.1:8101"), encoding="utf-8")

    class Casa:
        original = toml.read_text(encoding="utf-8")

        def abrir(self):
            cfg = config.carregar(toml)
            a = auth.Autenticador(cfg)
            o = oauth.OAuth(cfg, a)
            a.oauth = o
            return cfg, a, o

        def repor(self):
            """só o basalt.toml antigo volta ao sítio (uma cópia reposta à mão) e o servidor arranca de novo sobre a mesma base."""
            toml.write_text(self.original, encoding="utf-8")
            return self.abrir()

        def marca(self, email):
            c = sqlite3.connect(str(dados / "oauth.sqlite"))
            try:
                return c.execute("SELECT 1 FROM meta WHERE chave=?", (MARCA + email,)).fetchone() is not None
            finally:
                c.close()

        def vivas(self, email):
            c = sqlite3.connect(str(dados / "oauth.sqlite"))
            try:
                return c.execute("SELECT COUNT(*) FROM familias WHERE email=? AND revogada IS NULL", (email,)).fetchone()[0]
            finally:
                c.close()

    k = Casa()
    k.toml, k.dados = toml, dados
    return k


def _senha(casa, email=ANA):
    return ["--config", str(casa.toml), "utilizador", "senha", email, "--senha", OUTRA]


def _correr(args):
    """(código de saída, texto da falha, interrompido?) de `basalt …` neste processo."""
    try:
        cli.main(args)
    except SystemExit as e:
        return (e.code if isinstance(e.code, int) else 1), str(e.code), False
    except KeyboardInterrupt:
        return 130, "", True
    return 0, "", False


def _na_gravacao(monkeypatch, antes=None, depois=None):
    """`antes()` corre depois da primeira revogação e ANTES de o basalt.toml mudar; `depois()` logo a seguir à troca."""
    real = auth.gravar_toml

    def gravar(caminho, texto):
        if antes:
            antes()
        real(caminho, texto)
        if depois:
            depois()
    monkeypatch.setattr(auth, "gravar_toml", gravar)


def _prender_a_base(casa, monkeypatch, presas):
    """outro processo (uma cópia de segurança, p. ex.) segura a base para escrita; a linha de comandos deixa de esperar por ela."""
    monkeypatch.setattr(oauth, "ESPERA_S", 0)
    c = sqlite3.connect(str(casa.dados / "oauth.sqlite"), isolation_level=None)
    c.execute("BEGIN IMMEDIATE")
    presas.append(c)


def _soltar(presas):
    for c in presas:
        c.execute("ROLLBACK")
        c.close()
    del presas[:]


def _interromper_a_segunda(monkeypatch):
    real = oauth.revogar_na_base
    vezes = []

    def revogar(*a, **k):
        vezes.append(1)
        if len(vezes) == 2:
            raise KeyboardInterrupt("interrompido a meio")
        return real(*a, **k)
    monkeypatch.setattr(oauth, "revogar_na_base", revogar)


# ───────────────────────── 1. a ligação pedida a meio não vale depois de repor o basalt.toml ─────────────────────────
@pytest.mark.parametrize("segunda", ["normal", "ocupada", "interrompida"])
def test_token_pedido_a_meio_nao_vale_com_o_toml_antigo_reposto(casa, monkeypatch, segunda):
    cfg, a, o = casa.abrir()
    u = cfg.utilizador(ANA)
    velho, _ = o.token_pessoal(u, "antes", o.geracao())
    nasceu, presas = [], []

    def pedir():
        try:
            nasceu.append(o.token_pessoal(u, "a meio", o.geracao())[0])
        except oauth.Ocupado:
            pass
    _na_gravacao(monkeypatch, pedir, (lambda: _prender_a_base(casa, monkeypatch, presas)) if segunda == "ocupada" else None)
    if segunda == "interrompida":
        _interromper_a_segunda(monkeypatch)
    try:
        rc, msg, interrompido = _correr(_senha(casa))
    finally:
        _soltar(presas)
    assert casa.toml.read_text(encoding="utf-8") != casa.original, "a senha não chegou a mudar"
    assert interrompido == (segunda == "interrompida")
    _, _, novo = casa.repor()
    assert novo.utilizador_do_token(velho) is None
    assert not nasceu or novo.utilizador_do_token(nasceu[0]) is None, \
        "a ligação nascida entre a revogação e a troca do basalt.toml vale depois de o basalt.toml antigo ser reposto"
    if segunda == "ocupada":
        assert rc != 0, "a segunda passagem pela base falhou e o comando saiu com 0"
        assert "ficou guardada" in msg and "não consegui fechar" in msg, msg
    if segunda == "normal":
        assert rc == 0 and not casa.marca(ANA)


def test_a_meio_o_servidor_responde_ocupado_e_nada_nasce(casa, monkeypatch):
    """o pedido que chega entre a revogação e a troca recebe «tenta outra vez» (503) — já nem chega a nascer para ser revogado."""
    cfg, a, o = casa.abrir()
    u = cfg.utilizador(ANA)
    o._ligar().close()                                   # a base existe (o servidor já arrancou alguma vez)
    visto = []

    def pedir():
        visto.append(casa.marca(ANA))
        with pytest.raises(oauth.Ocupado):
            o.token_pessoal(u, "a meio", o.geracao())
        _, _, outro = casa.abrir()                       # o servidor reiniciado a meio: a marca está na base, não na memória
        with pytest.raises(oauth.Ocupado):
            outro.token_pessoal(u, "a meio, reiniciado", outro.geracao())
        visto.append(casa.vivas(ANA))
    _na_gravacao(monkeypatch, pedir)
    assert _correr(_senha(casa))[0] == 0
    assert visto == [True, 0]
    assert not casa.marca(ANA) and casa.vivas(ANA) == 0


def test_pedido_ja_dentro_da_transaccao_quando_o_toml_troca(casa, monkeypatch):
    """o pedido entra na transacção que cria a ligação depois da primeira revogação e fica parado logo a seguir a conferir a
    conta; a linha de comandos troca o basalt.toml e acaba; só então o pedido continua. Criava o token com a conta de antes."""
    cfg, a, o = casa.abrir()
    u = cfg.utilizador(ANA)
    o.token_pessoal(u, "antes", o.geracao())
    monkeypatch.setattr(oauth, "ESPERA_S", 0)
    dentro, soltar = threading.Event(), threading.Event()
    nasceu, recusado = [], []
    real = o._mesma_conta

    def mesma(*args, **k):
        try:
            r = real(*args, **k)
        except BaseException:
            recusado.append(1)
            dentro.set()
            raise
        dentro.set()
        assert soltar.wait(10)
        return r
    monkeypatch.setattr(o, "_mesma_conta", mesma)

    def pedido():
        try:
            nasceu.append(o.token_pessoal(u, "a meio", o.geracao())[0])
        except oauth.Ocupado:
            pass
    fio = threading.Thread(target=pedido)

    def arrancar():
        fio.start()
        assert dentro.wait(10)
        if recusado:
            fio.join(10)                                 # recusado: a transacção dele já se desfez
    _na_gravacao(monkeypatch, arrancar)
    try:
        rc, msg, _ = _correr(_senha(casa))
        antes_de_soltar = list(nasceu)
    finally:
        soltar.set()
        fio.join(10)
    assert not fio.is_alive() and not antes_de_soltar
    assert rc != 0 or not nasceu, "o comando saiu com 0 e a ligação nasceu depois de ele acabar"
    _, _, novo = casa.repor()
    assert not nasceu or novo.utilizador_do_token(nasceu[0]) is None, \
        "a ligação criada depois de a linha de comandos acabar vale com o basalt.toml antigo reposto"
    assert casa.vivas(ANA) == 0


def test_controlo_pedido_dentro_da_transaccao_ANTES_da_revogacao(casa, monkeypatch):
    """controlo: o pedido já conferiu a conta quando a linha de comandos chega — ela não consegue revogar (a base é dele), não
    mexe no basalt.toml e sai com erro; o pedido acaba e o token vale, porque a conta não mudou."""
    cfg, a, o = casa.abrir()
    u = cfg.utilizador(ANA)
    monkeypatch.setattr(oauth, "ESPERA_S", 0)
    dentro, soltar = threading.Event(), threading.Event()
    nasceu = []
    real = o._mesma_conta

    def mesma(*args, **k):
        r = real(*args, **k)
        dentro.set()
        assert soltar.wait(10)
        return r
    monkeypatch.setattr(o, "_mesma_conta", mesma)
    fio = threading.Thread(target=lambda: nasceu.append(o.token_pessoal(u, "primeiro", o.geracao())[0]))
    fio.start()
    try:
        assert dentro.wait(10)
        rc, msg, _ = _correr(_senha(casa))
    finally:
        soltar.set()
        fio.join(10)
    assert rc != 0 and "não mexi no basalt.toml" in msg, msg
    assert casa.toml.read_text(encoding="utf-8") == casa.original
    assert nasceu and o.utilizador_do_token(nasceu[0]) is not None
    assert not casa.marca(ANA)


# ───────────────────────── 2. a marca vale para a validação e sai sozinha quando ninguém está a meio ─────────────────────────
def test_com_a_marca_na_base_nenhum_token_da_conta_vale(casa):
    cfg, a, o = casa.abrir()
    da_ana, _ = o.token_pessoal(cfg.utilizador(ANA), "ana", o.geracao())
    do_rui, _ = o.token_pessoal(cfg.utilizador(RUI), "rui", o.geracao())
    c = sqlite3.connect(str(casa.dados / "oauth.sqlite"))
    c.execute("INSERT INTO meta (chave, valor) VALUES (?, '0')", (MARCA + ANA,))
    c.commit()
    assert o.utilizador_do_token(da_ana) is None
    assert o.utilizador_do_token(do_rui) is not None    # só a conta marcada
    c.execute("DELETE FROM meta WHERE chave=?", (MARCA + ANA,))
    c.commit()
    c.close()
    assert o.utilizador_do_token(da_ana) is not None    # controlo


@pytest.mark.parametrize("quando", ["antes da troca", "depois da troca"])
def test_marca_que_sobrou_sai_no_pedido_seguinte(casa, monkeypatch, quando):
    """o comando morre a meio (antes ou depois de trocar o basalt.toml): a marca fica. Ninguém está a editar o basalt.toml, por
    isso o servidor tira-a no primeiro pedido de ligação dessa conta — revogando tudo outra vez — e o pedido segue."""
    cfg, a, o = casa.abrir()
    velho, _ = o.token_pessoal(cfg.utilizador(ANA), "antes", o.geracao())

    def morrer():
        raise KeyboardInterrupt("morto a meio")
    if quando == "antes da troca":
        _na_gravacao(monkeypatch, antes=morrer)
    else:
        _interromper_a_segunda(monkeypatch)
    rc, _, interrompido = _correr(_senha(casa))
    assert interrompido and casa.marca(ANA)
    assert (casa.toml.read_text(encoding="utf-8") == casa.original) == (quando == "antes da troca")
    a.reler_se_mudou()                                   # o pedido seguinte relê o basalt.toml (se mudou)
    u = a.cfg.utilizador(ANA)
    token, _ = o.token_pessoal(u, "depois", o.geracao())
    assert not casa.marca(ANA)
    assert o.utilizador_do_token(token) is not None
    assert o.utilizador_do_token(velho) is None and casa.vivas(ANA) == 1


def test_marca_que_sobrou_nao_sai_com_alguem_a_editar_o_toml(casa):
    cfg, a, o = casa.abrir()
    u = cfg.utilizador(ANA)
    o._ligar().close()
    assert oauth.revogar_na_base(casa.dados, ANA, mudanca="abre") == 0
    with auth.trinco_toml(casa.toml):
        with pytest.raises(oauth.Ocupado):
            o.token_pessoal(u, "a meio", o.geracao())
        assert casa.marca(ANA)
    assert o.token_pessoal(u, "depois", o.geracao())[0]
    assert not casa.marca(ANA)


# ───────────────────────── 3. `novo` e `apagar`: o mesmo código de saída, sem saltar o resto ─────────────────────────
def test_apagar_com_a_base_ocupada_no_fim_sai_com_erro_mas_move_a_pasta(casa, monkeypatch):
    cfg, a, o = casa.abrir()
    do_rui, _ = o.token_pessoal(cfg.utilizador(RUI), "rui", o.geracao())
    raiz = cfg.espaco_de(cfg.utilizador(RUI)).criar().raiz
    (raiz / "nota.md").write_text("uma nota\n", encoding="utf-8")
    presas = []
    _na_gravacao(monkeypatch, depois=lambda: _prender_a_base(casa, monkeypatch, presas))
    try:
        rc, msg, _ = _correr(["--config", str(casa.toml), "utilizador", "apagar", RUI, "--sim"])
    finally:
        _soltar(presas)
    assert rc != 0 and "apagado" in msg and "não consegui fechar" in msg, msg
    assert config.carregar(casa.toml).utilizador(RUI) is None
    assert not raiz.exists() and list((casa.dados / "apagados").glob("*/nota.md")), "a pasta do espaço não foi movida"
    assert casa.marca(RUI) and casa.vivas(RUI) == 0
    _, _, novo = casa.repor()
    assert novo.utilizador_do_token(do_rui) is None
    assert oauth.eliminar_na_base(casa.dados, RUI) == 1   # `apagados eliminar` leva também a marca (tem o e-mail)
    assert not casa.marca(RUI)


def test_novo_com_a_base_ocupada_no_fim_sai_com_erro_e_a_conta_fica_criada(casa, monkeypatch):
    casa.abrir()[2]._ligar().close()                     # a base existe (o servidor já arrancou alguma vez)
    eva = "eva@exemplo.pt"
    presas = []
    _na_gravacao(monkeypatch, depois=lambda: _prender_a_base(casa, monkeypatch, presas))
    try:
        rc, msg, _ = _correr(["--config", str(casa.toml), "utilizador", "novo", eva, "--senha", OUTRA])
    finally:
        _soltar(presas)
    assert rc != 0 and "ficou criado" in msg and "não consegui fechar" in msg, msg
    cfg, a, o = casa.abrir()
    u = cfg.utilizador(eva)
    assert u is not None and cfg.espaco_de(u).raiz.is_dir()
    assert casa.marca(eva)
    token, _ = o.token_pessoal(u, "primeiro", o.geracao())   # ninguém a meio: a marca sai e a conta nova liga-se
    assert not casa.marca(eva) and o.utilizador_do_token(token) is not None


def test_controlo_sem_base_nao_ha_nada_a_marcar(casa):
    """a base das ligações nunca foi criada (o servidor nunca arrancou): o comando corre como antes e não a cria."""
    assert _correr(_senha(casa))[0] == 0
    assert not (casa.dados / "oauth.sqlite").exists()
    assert casa.toml.read_text(encoding="utf-8") != casa.original
