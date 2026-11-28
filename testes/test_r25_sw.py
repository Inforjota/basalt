"""r25 — a página mudou (JUNTAR_PROVENIENCIA_v1: a nota das duas versões do «Juntar à mão» leva a proveniência da nota que se
leu, e a pré-visualização compara a época persistente com ela), por isso a cache do service worker sobe para basalt-v19: o
activate tira a casca guardada da v18 e a cópia sem rede deixa de servir a página antiga. O protocolo fica em 5 (a conversa
página ↔ service worker não mudou). Falha no sw.js da ronda anterior (basalt-v18) pela razão certa."""
import shutil

import pytest

from test_sw import VER, sw

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="precisa do node")


def test_versao_da_cache_e_v19_e_o_activate_tira_as_da_v18_mas_guarda_as_marcas_e_a_epoca():
    assert VER == "basalt-v19", VER
    r = sw([], evento="activate", caches={"basalt-v18-app": ["/"], "basalt-v18-vendor": ["/static/vendor/x.js"],
                                          "basalt-v18-api-d-a": ["/api/notas"], "basaltcfg-epoca": ["/__epoca"],
                                          "basaltcfg-apagadas-d-a": ["/api/nota?nome=x"]})
    assert sorted(r["caches"]) == ["basaltcfg-apagadas-d-a", "basaltcfg-epoca"], r["caches"]
