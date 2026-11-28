"""Lê a dieta do nutricionista (PDF) com o Claude Sonnet e devolve dados estruturados.

O bot nunca cria nem muda a dieta: só transcreve o que está no documento.
A soma de calorias, quando o PDF não traz a meta, é feita pelo código (services/diet.py).
"""
import base64
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

import config

TipoRefeicao = Literal[
    "cafe_da_manha", "lanche_da_manha", "almoco", "lanche_da_tarde", "jantar", "ceia", "lanche", "pre_treino", "pos_treino"
]


class RefeicaoDieta(BaseModel):
    tipo: TipoRefeicao
    nome: str = Field(description="Nome como está no documento. Ex.: 'Café da manhã', 'Lanche 2'.")
    horario: str | None = Field(description="Horário indicado, como escrito. Ex.: '7h', '12:30'.")
    itens: str = Field(
        description="Alimentos e quantidades exatamente como prescritos, um por linha. "
        "Se houver opções/substituições, mantenha como 'Opção 1: ... / Opção 2: ...'."
    )
    kcal_estimado: float | None = Field(
        description="Calorias da refeição: o valor do documento, se houver; senão sua estimativa pela opção principal."
    )


class DietaExtraida(BaseModel):
    e_dieta: bool = Field(description="False se o documento não for um plano alimentar.")
    meta_kcal_informada: float | None = Field(description="Meta diária de kcal SÓ se estiver escrita no documento.")
    proteina_g: float | None = Field(description="Meta diária de proteína SÓ se escrita no documento.")
    carbo_g: float | None
    gordura_g: float | None
    refeicoes: list[RefeicaoDieta]
    observacoes: str | None = Field(description="Orientações gerais do nutricionista (água, suplementos, restrições), resumidas.")
    peso_kg_no_documento: float | None = Field(description="Peso do paciente, se aparecer no documento.")


PROMPT = """Este documento é o plano alimentar que o nutricionista passou para o paciente.
Transcreva fielmente: refeições, horários, alimentos e quantidades, metas diárias e orientações.
Regras:
- Não invente nem ajuste nada. Metas (kcal e macros) só se estiverem escritas.
- Quando uma refeição tem opções alternativas (ex.: 2 cafés da manhã diferentes), crie uma entrada para cada opção, com o MESMO `tipo`. A pessoa escolhe só uma por refeição.
- Substituições de um alimento dentro da mesma opção ficam no texto do item, entre colchetes.
- kcal_estimado por opção: use o valor do documento se existir; senão estime.
- Se não for um plano alimentar, marque e_dieta=false e deixe o resto vazio."""


class LeituraFalhou(Exception):
    pass


def read_diet(arquivo: bytes, media_type: str = "application/pdf") -> DietaExtraida:
    """Aceita PDF ou foto da dieta (image/jpeg, image/png)."""
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    dados = base64.standard_b64encode(arquivo).decode()
    bloco = ({"type": "document", "source": {"type": "base64", "media_type": media_type, "data": dados}}
             if media_type == "application/pdf"
             else {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": dados}})
    resp = client.beta.messages.parse(
        model=config.MODEL_LOOKUP,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{"role": "user", "content": [bloco, {"type": "text", "text": PROMPT}]}],
        output_format=DietaExtraida,
        output_config={"effort": "medium"},
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise LeituraFalhou(f"stop_reason={resp.stop_reason}")
    return resp.parsed_output
