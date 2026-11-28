"""ronda 25 (negações): dizer que NÃO há palavra-passe não é escrever uma.

«sudo sem palavra-passe (ver a configuração). Modelo = DS1825+» ficava retida como se «DS1825+» fosse a palavra-passe: a
palavra-chave, até 40 caracteres e um «=» chegavam, mesmo com a frase já fechada. A excepção é estreita — negação colada à
última palavra-chave, fim de frase antes do «:»/«=» e um rótulo próprio a seguir — e tudo o resto continua retido.

Os valores dos casos maus montam-se aos bocados para este ficheiro não ter, ele próprio, uma password escrita.
"""
import pytest

from basalt import segredos

V = "Abc" + "123!" + "xyz"            # com algarismo e símbolo
L = "minha" + "palavra" + "secreta"   # só letras, 12+

BONS = [
    "sudo sem palavra-passe (`/etc/sudoers.d/ana`). NAS = DS1825+",          # o caso que ficou retido
    "O servidor não tem password. Modelo = DS1825+",
    "Não usa senha! Firmware: v7.2.1-b3",
    "sem qualquer palavra-passe; modelo: RT-AX58U",
    "SSH without password. Model = DS1825+",
    "no password (key only). Port = 2222ab",
    "The guest network doesn't need a password. Channel: 5GHz-36",
    "entra sem palavra-passe. Fabricante: DiskStation",                      # só letras, com maiúscula no meio
]

MAUS = [
    "senha do NAS: " + V,                                    # a declaração simples
    "password=" + V,
    "sem password antes; a senha nova: " + V,                # a ÚLTIMA palavra-chave não é negada
    "o router vinha sem password e pus = " + V,              # a frase não acabou
    "mete no password do router: " + V,                      # «no» português, sem fim de frase
    "sem palavra-passe: " + V,                               # negação mas o valor é da própria declaração
    "Antes: sem password. Agora = " + V,                     # continuação: ainda fala da password
    "sem password. A nova = " + V,
    "no password. Key = " + V,
    "sem senha. Código: " + V,
    "sem password. = " + V,                                  # sem rótulo
    "sem senha. 2 = " + V,                                   # rótulo sem palavra
    "sem senha. NAS = x; senha: " + V,                       # outra declaração a seguir
    "não tem password, router = " + V,                       # vírgula não fecha a frase
    "sem a senha antiga. A senha: " + L,                     # só letras, última palavra-chave não negada
    "password: " + L,
]


@pytest.mark.parametrize("texto", BONS)
def test_dizer_que_nao_ha_palavra_passe_nao_fica_retido(texto):
    assert not segredos.tem_segredo_texto(texto)


@pytest.mark.parametrize("texto", MAUS)
def test_password_escrita_continua_retida(texto):
    assert segredos.tem_segredo_texto(texto)


def test_o_resto_da_nota_continua_a_ser_visto():
    """a excepção salta só aquela declaração: uma password noutra linha da mesma nota continua a reter a nota."""
    nota = "sudo sem palavra-passe (ver a configuração). NAS = DS1825+\n\nsenha do NAS: " + V + "\n"
    assert segredos.tem_segredo_texto(nota)
    assert not segredos.tem_segredo_texto(nota.split("\n\n")[0])


def test_mascarar_continua_a_tapar_os_valores():
    """o registo e os avisos não mudam: mascarar tapa por excesso (aqui tapar a mais é o lado seguro)."""
    assert V not in segredos.mascarar("senha do NAS: " + V)
    assert V not in segredos.mascarar("Antes: sem password. Agora = " + V)
