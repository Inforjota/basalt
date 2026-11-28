"""r25 (JUNTAR_PROVENIENCIA_v1) — em Chromium do Playwright contra `pagina_falsa.py`.

O «Juntar à mão» de um conflito abre o editor com uma nota NOVA (as duas versões com as marcas). Essa nota não vinha no registo
das leituras, por isso o editor tirava um retrato de agora, sem época persistente, e a pré-visualização — que desde a r22 lê a
época persistente (a cache `basaltcfg-epoca`) — não tinha com que a comparar: uma troca de conta noutro separador que, neste, só
a época persistente já mostra deixava a pré-visualização voltar a desenhar o texto de A. A nota normal travava a mesma mudança.
Agora a nota das duas versões leva a proveniência da nota que se leu.

O 1.º teste falha na página da ronda anterior (`BASALT_STATIC=<cópia antiga>/basalt/static`); o controlo passa nas duas."""
import pytest

from pagina_falsa import esperar, reset
from test_r22_pagina import CONFLITO, PREVIEW_COM, _escrever
from test_r22_preview_epoca import EPOCA_SO_PERSISTENTE
from test_ronda13b_pagina import _aberta

pytestmark = pytest.mark.lento


def _juntar_a_mao(contexto, base):
    reset(nota_texto="PRIVADO_A")
    ctx, page = _aberta(contexto, base)
    page.evaluate(CONFLITO)
    page.evaluate("location.hash = '#/nota/n1'")
    page.wait_for_selector("#conf-mao", timeout=8000)
    page.click("#conf-mao")
    page.wait_for_selector("#ed-gravar", timeout=8000)
    assert esperar(page, "document.body.innerText.indexOf('TEU_PRIVADO_A') !== -1"), "pré-condição: o editor com as duas versões"
    page.wait_for_timeout(400)
    return page


def test_r25_juntar_a_mao_pre_visualizacao_nao_desenha_com_a_epoca_persistente_mudada(base, contexto):
    page = _juntar_a_mao(contexto, base)
    assert page.evaluate("window.__t.dono()") == "d-ana", "pré-condição: a cópia é de A"
    page.evaluate(EPOCA_SO_PERSISTENTE)
    _escrever(page, " NOVO_A")
    page.wait_for_timeout(1500)
    assert not page.evaluate(PREVIEW_COM.format(t="NOVO_A")), \
        f"a pré-visualização do «Juntar à mão» desenhou-se com a época persistente mudada: {page.inner_text('#ed-preview')[:300]!r}"
    assert "mudou" in page.inner_text("#ed-preview"), "a pré-visualização devia dizer porque não se desenha"


def test_controlo_r25_juntar_a_mao_pre_visualizacao_com_a_epoca_igual_desenha_se(base, contexto):
    page = _juntar_a_mao(contexto, base)
    _escrever(page, " NOVO_A")
    assert esperar(page, PREVIEW_COM.format(t="NOVO_A")), "controlo: a pré-visualização devia desenhar-se"
