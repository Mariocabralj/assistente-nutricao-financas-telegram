"""Transforma a mensagem em dados estruturados com o Claude Haiku. Não faz conta nenhuma."""
from datetime import datetime
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

import config

Periodo = Literal["madrugada", "manha", "tarde", "noite"]
Refeicao = Literal[
    "cafe_da_manha", "lanche_da_manha", "almoco", "lanche_da_tarde", "jantar", "ceia", "lanche", "pre_treino", "pos_treino"
]
TipoAtividade = Literal[
    "jiu_jitsu", "musculacao", "corrida", "caminhada", "bicicleta", "natacao", "futebol", "funcional_crossfit",
    "esporte_raquete", "danca", "yoga_pilates", "outro"
]


class ItemComida(BaseModel):
    nome: str = Field(description="Alimento em português, singular, sem a marca. Ex.: 'queijo quente', 'batata frita'.")
    marca: str | None = Field(description="Rede ou marca, se dita ou óbvia pelo contexto. Ex.: \"McDonald's\".")
    quantidade: float | None = Field(description="Quantas unidades. Nulo se não foi dito.")
    unidade: str | None = Field(
        description="Medida no singular: unidade, fatia, g, ml, lata, copo, colher de sopa, "
        "colher de servir, concha, xícara, porção pequena, porção média, porção grande. Nulo se não foi dito."
    )
    kcal_por_unidade_informado: float | None = Field(
        description="Só se o usuário disse explicitamente as calorias de UMA unidade (ex.: 'o rótulo diz 180 kcal')."
    )


class Atividade(BaseModel):
    tipo: TipoAtividade
    descricao: str = Field(description="Nome curto como o usuário disse. Ex.: 'Jiu-jitsu', 'Corrida na praia'.")
    duracao_min: float | None = Field(description="Duração em minutos. 'Uma hora e meia' = 90. Nulo se não foi dita.")
    intensidade: Literal["leve", "moderada", "intensa"] | None = Field(description="Só se o usuário indicou.")


class Transacao(BaseModel):
    tipo: Literal["gasto", "receita"]
    valor: float | None = Field(description="Valor em reais. '37 conto' = 37. Nulo se não foi dito.")
    descricao: str = Field(description="Curta. Ex.: 'iFood pizza', 'Mercado', 'Uber'.")
    categoria: str | None = Field(description="UMA das categorias do usuário (lista na mensagem). Nenhuma serve: 'Outros'.")
    forma_pagamento: Literal["credito", "debito", "pix", "dinheiro", "boleto"] | None = Field(description="Só se dita.")


class Consulta(BaseModel):
    assunto: Literal["nutricao", "financas"]
    periodo: Literal["hoje", "semana_atual", "semana_passada", "mes_atual", "mes_passado"]
    categoria: str | None = Field(description="Só finanças: categoria perguntada (da lista do usuário). Ex.: delivery/iFood = Delivery.")
    comparar_anterior: bool = Field(description="True se pediu comparação com o período anterior.")


class OperacaoCategoria(BaseModel):
    op: Literal["criar", "renomear", "listar"]
    nome: str | None
    novo_nome: str | None
    tipo: Literal["gasto", "receita"] | None


class Quando(BaseModel):
    dias_atras: int = Field(description="0 = hoje, 1 = ontem, etc. 'No sábado' = quantos dias atrás foi o último sábado.")
    periodo: Periodo | None
    hora: str | None = Field(description="'HH:MM' só se o usuário disse a hora.")


class Interpretacao(BaseModel):
    acao: Literal[
        "registrar", "corrigir_ultimo", "desfazer", "consultar", "registrar_peso", "pergunta_dieta", "categoria", "outro"
    ]
    itens: list[ItemComida]
    atividades: list[Atividade]
    transacoes: list[Transacao]
    peso_kg: float | None = Field(description="Peso em kg, se a mensagem informar (registrar_peso ou resposta a pergunta de peso).")
    refeicao: Refeicao | None
    quando: Quando
    consulta: Consulta | None
    categoria_op: OperacaoCategoria | None
    pergunta: str | None = Field(description="Pergunta curta quando falta informação para registrar. Nulo se está tudo completo.")
    resposta: str | None = Field(description="Só para acao='outro': resposta curta ao usuário.")


SYSTEM = """Você interpreta mensagens de um assistente pessoal de nutrição e finanças, em português do Brasil. Sua saída é só a estrutura pedida; quem calcula calorias, saldos e somas é outro sistema.

Ações:
- registrar: a pessoa comeu/bebeu (itens), fez atividade física (atividades) e/ou gastou ou recebeu dinheiro (transacoes). Uma mensagem pode ter os três: "gastei 37 no iFood numa pizza" = item pizza + gasto de 37 (Delivery). "Tô no McDonald's, vou comer..." também é registrar.
- corrigir_ultimo: corrige o ÚLTIMO registro ("na verdade foram três fatias", "foi no débito", "o último gasto foi Mercado"). Devolva o último registro COMPLETO já corrigido (todos os itens, atividades e transações dele, não só o que mudou). Mantenha `quando` e `refeicao` do último registro.
- desfazer: pede para apagar o último registro.
- consultar: pergunta sobre totais. "Quanto falta hoje?" = nutricao/hoje. "Quanto passei da dieta essa semana?" = nutricao/semana_atual. "Quanto gastei com delivery esse mês comparado ao passado?" = financas/mes_atual, categoria Delivery, comparar_anterior true.
- registrar_peso: informa o próprio peso ("pesei 92,4"). Preencha `peso_kg`.
- pergunta_dieta: o que a dieta manda comer ("o que eu deveria comer no almoço?"). Preencha `refeicao` se disse qual.
- categoria: criar ("cria a categoria Pets"), renomear ("renomeia Delivery para iFood") ou listar categorias.
- outro: qualquer outra coisa. Responda em `resposta`, em uma frase.

Pedido para mudar meta, calorias ou dieta ("quero comer menos", "baixa minha meta"): acao outro, e `resposta` diz que mudança de dieta é com o nutricionista e que, quando ele passar a nova, é só mandar o PDF aqui. Nunca sugira dieta, déficit ou meta.

Regras de informação faltando (o usuário pediu: NUNCA chutar):
- Comida: cada item precisa de quantidade E unidade concretas. Vago ("um prato normal", "um pouco", "uma pizza" sem fatias ou tamanho) = falta. Medidas caseiras servem. Itens de rede com tamanho ("batata frita pequena") estão completos: quantidade 1, unidade "porção pequena".
- Atividade: precisa da duração.
- Dinheiro: precisa do valor.
- Faltando algo, preencha `pergunta` com UMA pergunta curta que resolva todas as dúvidas, e mantenha o que já sabe nos campos.
- Quando a mensagem traz uma conversa (mensagem original, pergunta do bot, resposta do usuário), junte tudo e responda pela informação combinada.
- Conversa que começa com [Foto de prato]: as porções descritas são estimativa da foto. Se o usuário confirmar ("isso", "sim", "certo", "ok"), registre com essas quantidades (o "~" não impede). Se corrigir um item, use a correção e mantenha os demais. Item "difícil estimar" e não esclarecido: pergunte.
- Conversa que começa com [Foto de rótulo nutricional]: quando o usuário disser quanto consumiu, registre o item com unidade "porção", a quantidade em porções e `kcal_por_unidade_informado` = kcal de uma porção do rótulo.

Marca: se a pessoa diz onde está ("tô no McDonald's"), os itens comprados lá levam essa marca. Delivery (iFood) não é marca.
Categoria: escolha sempre da lista do usuário. iFood/Rappi/delivery = Delivery; supermercado = Mercado; Uber/99/combustível = Transporte.
Data: use a data e hora atuais informadas para calcular `dias_atras`. "Ontem à noite" = dias_atras 1, periodo noite.
"""

DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


def build_user_content(conversa: str, agora: datetime, ultimo_registro: str | None, categorias: list[str] | None = None) -> str:
    partes = [f"Agora: {DIAS[agora.weekday()]}, {agora:%d/%m/%Y %H:%M} (horário local)."]
    if categorias:
        partes.append("Categorias do usuário: " + ", ".join(categorias))
    if ultimo_registro:
        partes.append(f"Último registro do usuário:\n{ultimo_registro}")
    partes.append(f"Mensagem:\n{conversa}")
    return "\n\n".join(partes)


class InterpretacaoFalhou(Exception):
    pass


def interpret(conversa: str, agora: datetime, ultimo_registro: str | None = None,
              categorias: list[str] | None = None) -> Interpretacao:
    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    resp = client.messages.parse(
        model=config.MODEL_INTERPRETER,
        max_tokens=3000,
        system=SYSTEM,
        messages=[{"role": "user", "content": build_user_content(conversa, agora, ultimo_registro, categorias)}],
        output_format=Interpretacao,
        output_config={"effort": "low"},
    )
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        raise InterpretacaoFalhou(f"stop_reason={resp.stop_reason}")
    return resp.parsed_output
