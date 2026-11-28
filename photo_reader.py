"""Lê uma foto com o Claude Sonnet: prato de comida, rótulo nutricional ou dieta.

A foto vira TEXTO (o que foi visto + porções estimadas). Esse texto entra no mesmo fluxo de pergunta
e confirmação das mensagens escritas: nada é gravado sem você confirmar as quantidades.
"""
import base64
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

import config


class LeituraFoto(BaseModel):
    tipo: Literal["prato", "rotulo", "dieta", "outro"] = Field(
        description="prato = comida ou bebida para consumir; rotulo = tabela nutricional/embalagem; "
        "dieta = plano alimentar do nutricionista; outro = qualquer outra coisa."
    )
    descricao: str = Field(
        description="prato: um alimento por linha com a porção estimada em medida caseira ou gramas "
        "(ex.: 'arroz branco: ~4 colheres de servir'). Inclua marca/rede se visível. "
        "rotulo: nome do produto, tamanho da porção e kcal, proteína, carboidrato e gordura POR PORÇÃO. "
        "dieta ou outro: uma frase."
    )
    pergunta: str = Field(
        description="prato: pergunta curta pedindo para confirmar ou corrigir as quantidades. "
        "rotulo: pergunta quanto a pessoa consumiu. dieta/outro: vazio."
    )


PROMPT = """Foto enviada ao meu diário alimentar. {legenda}
Identifique o que é. Se for prato, liste cada alimento e estime a porção pelo tamanho do prato, talheres e embalagens.
Seja honesto: se a porção for difícil de estimar, diga "difícil estimar" na linha do alimento."""


class FotoFalhou(Exception):
    pass


def read_photo(imagem: bytes, legenda: str | None, media_type: str = "image/jpeg") -> LeituraFoto:
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    texto = PROMPT.format(legenda=f'Legenda do usuário: "{legenda}".' if legenda else "Sem legenda.")
    resp = client.beta.messages.parse(
        model=config.MODEL_LOOKUP,
        max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                         "data": base64.standard_b64encode(imagem).decode()}},
            {"type": "text", "text": texto},
        ]}],
        output_format=LeituraFoto,
        output_config={"effort": "low"},
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise FotoFalhou(f"stop_reason={resp.stop_reason}")
    return resp.parsed_output
