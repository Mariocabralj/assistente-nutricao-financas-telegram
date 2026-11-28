"""Pesquisa na internet as calorias e macros de um alimento que o bot ainda não conhece.

Usa o Claude Sonnet com a ferramenta de busca da Anthropic. Só é chamado quando o cache falha;
o resultado vai para o cache e o mesmo alimento não é pesquisado de novo.
"""
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

import config


class FatosNutricionais(BaseModel):
    gramas_por_unidade: float | None = Field(description="Peso de UMA unidade na medida pedida, se a fonte informar.")
    kcal: float = Field(description="Calorias de UMA unidade na medida pedida.")
    proteina_g: float
    carbo_g: float
    gordura_g: float
    fonte: str = Field(description="Nome curto da fonte. Ex.: 'mcdonalds.com.br', 'TACO', 'Open Food Facts', 'estimativa'.")
    fonte_url: str | None
    confianca: Literal["alta", "media", "baixa"] = Field(
        description="alta = tabela oficial da marca ou TACO para esse item; media = fonte confiável de item parecido; baixa = estimativa."
    )


PROMPT = """Encontre calorias e macronutrientes de UMA unidade deste alimento, consumido no Brasil:

Alimento: {nome}
Marca/rede: {marca}
Medida: 1 {unidade}

Ordem de preferência das fontes:
1. Tabela nutricional oficial da marca no Brasil (site da rede, PDF oficial).
2. TACO (Tabela Brasileira de Composição de Alimentos) para comida caseira e in natura.
3. Open Food Facts ou rótulo do fabricante para produto embalado.
4. Outras fontes confiáveis (USDA, tabelas de nutricionistas).

Se a fonte dá valores por 100 g, converta para a medida pedida usando o peso típico dela e informe esse peso em gramas_por_unidade.
Se não achar fonte confiável, estime pelo alimento mais parecido e marque confianca "baixa" e fonte "estimativa".
"""


class BuscaFalhou(Exception):
    pass


def lookup(nome: str, marca: str | None, unidade: str) -> FatosNutricionais:
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    messages = [{"role": "user", "content": PROMPT.format(nome=nome, marca=marca or "nenhuma", unidade=unidade)}]
    for _ in range(4):  # a busca pode pausar o turno (pause_turn); continua de onde parou
        resp = client.beta.messages.parse(
            model=config.MODEL_LOOKUP,
            max_tokens=8000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # se o modelo recusar, o servidor tenta outro modelo
            tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 3}],
            messages=messages,
            output_format=FatosNutricionais,
            output_config={"effort": "low"},
        )
        if resp.stop_reason == "pause_turn":
            messages = [*messages, {"role": "assistant", "content": resp.content}]
            continue
        if resp.stop_reason == "refusal" or resp.parsed_output is None:
            raise BuscaFalhou(f"stop_reason={resp.stop_reason}")
        return resp.parsed_output
    raise BuscaFalhou("busca não terminou")
