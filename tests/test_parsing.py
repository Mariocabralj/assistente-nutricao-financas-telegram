"""Parsing das frases reais.

Estes testes chamam o Claude Haiku de verdade (custam frações de centavo) e só rodam
quando ANTHROPIC_API_KEY está no .env. Sem a chave, aparecem como 'skipped'.
"""
import json
from pathlib import Path

import pytest

import config
from interpreter import interpret
from services.finance import PADRAO_GASTO, PADRAO_RECEITA
from services.nutrition import normalize

FRASES = json.loads((Path(__file__).parent / "fixtures" / "frases.json").read_text(encoding="utf-8"))
CATEGORIAS = PADRAO_GASTO + PADRAO_RECEITA

pytestmark = pytest.mark.skipif(not config.ANTHROPIC_API_KEY, reason="sem ANTHROPIC_API_KEY no .env")


def _confere(obj, esperado: dict):
    for campo, valor in esperado.items():
        atual = getattr(obj, campo)
        if isinstance(valor, str):
            assert valor in normalize(str(atual)), f"{campo}: {atual!r}"
        else:
            assert atual == valor, f"{campo}: {atual!r}"


@pytest.mark.parametrize("caso", FRASES, ids=[c["frase"][:40] for c in FRASES])
def test_frase_real(caso, agora):
    r = interpret(caso["frase"], agora, caso.get("ultimo_registro"), CATEGORIAS)
    e = caso["espera"]

    if "acao" in e:
        assert r.acao in e["acao"], r.acao
    if "pergunta" in e:
        assert bool(r.pergunta) == e["pergunta"], f"pergunta={r.pergunta!r}"
    if "n_itens" in e:
        assert len(r.itens) == e["n_itens"], [i.nome for i in r.itens]
    if "dias_atras" in e:
        assert r.quando.dias_atras == e["dias_atras"]
    if "refeicao" in e:
        assert r.refeicao == e["refeicao"]
    if "peso_kg" in e:
        assert r.peso_kg == e["peso_kg"]
    if "resposta_contem" in e:
        assert e["resposta_contem"] in normalize(r.resposta)
    if "marca_em_todos" in e:
        assert all(e["marca_em_todos"] in normalize(i.marca) for i in r.itens)
    if "consulta" in e:
        _confere(r.consulta, e["consulta"])
    if "categoria_op" in e:
        _confere(r.categoria_op, e["categoria_op"])
    for esperado in e.get("itens", []):
        achados = [i for i in r.itens if esperado["nome"] in normalize(i.nome)]
        assert achados, f"não achou {esperado['nome']} em {[i.nome for i in r.itens]}"
        _confere(achados[0], {k: v for k, v in esperado.items() if k != "nome"})
    for lista, chave in (("atividades", "atividades"), ("transacoes", "transacoes")):
        esperados = e.get(chave, [])
        if esperados:
            atuais = getattr(r, lista)
            assert len(atuais) == len(esperados), atuais
            for a, x in zip(atuais, esperados):
                _confere(a, x)
