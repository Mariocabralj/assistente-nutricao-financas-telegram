"""Lê PDFs: decide se é dieta ou extrato bancário (Haiku, barato) e lê o extrato (Sonnet)."""
import base64
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

import config


class TipoDocumento(BaseModel):
    tipo: Literal["dieta", "extrato", "outro"] = Field(
        description="dieta = plano alimentar; extrato = extrato de conta ou fatura de cartão; outro = qualquer outra coisa.")


class Lancamento(BaseModel):
    data: str = Field(description="AAAA-MM-DD")
    descricao: str
    valor: float = Field(description="Valor positivo em reais.")
    tipo: Literal["gasto", "receita"]
    categoria: str = Field(description="Uma das categorias do usuário (lista abaixo). Nenhuma serve: 'Outros'.")
    ignorar: bool = Field(description="True para pagamento de fatura, transferência entre contas do próprio titular, "
                                      "aplicação/resgate de investimento, estorno que anula outro lançamento.")


class Extrato(BaseModel):
    e_extrato: bool
    tipo_documento: Literal["conta", "fatura"]
    lancamentos: list[Lancamento]


def _pdf(pdf: bytes) -> dict:
    return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                           "data": base64.standard_b64encode(pdf).decode()}}


class LeituraFalhou(Exception):
    pass


def classify_pdf(pdf: bytes) -> str:
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    resp = client.messages.parse(
        model=config.MODEL_INTERPRETER, max_tokens=500,
        messages=[{"role": "user", "content": [_pdf(pdf), {"type": "text", "text": "Que tipo de documento é este?"}]}],
        output_format=TipoDocumento, output_config={"effort": "low"},
    )
    if resp.parsed_output is None:
        raise LeituraFalhou(f"stop_reason={resp.stop_reason}")
    return resp.parsed_output.tipo


PROMPT = """Este é um extrato bancário ou fatura de cartão do usuário (provavelmente Nubank).
Liste TODOS os lançamentos, cada um com data, descrição, valor positivo, se é gasto ou receita e a categoria.
Em fatura de cartão, compras são gastos; pagamentos recebidos da fatura marque ignorar=true.
Categorias do usuário: {categorias}"""


def read_statement(pdf: bytes, categorias: list[str]) -> Extrato:
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    with client.beta.messages.stream(
        model=config.MODEL_LOOKUP, max_tokens=32000,
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        messages=[{"role": "user", "content": [_pdf(pdf), {"type": "text", "text": PROMPT.format(categorias=", ".join(categorias))}]}],
        output_format=Extrato, output_config={"effort": "low"},
    ) as stream:
        resp = stream.get_final_message()
    if resp.stop_reason in ("refusal", "max_tokens") or resp.parsed_output is None:
        raise LeituraFalhou(f"stop_reason={resp.stop_reason}")
    return resp.parsed_output
