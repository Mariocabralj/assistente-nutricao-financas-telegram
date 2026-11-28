"""Finanças: categorias, lançamentos, consultas por período. Dinheiro sempre em centavos (inteiro)."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from repo.models import Category, Transaction
from services.nutrition import normalize

PADRAO_GASTO = ["Alimentação", "Delivery", "Mercado", "Transporte", "Lazer", "Assinaturas", "Saúde",
                "Moradia", "Educação", "Compras", "Outros"]
PADRAO_RECEITA = ["Salário", "Outras receitas"]
PAGAMENTO = {"credito": "crédito", "debito": "débito", "pix": "Pix", "dinheiro": "dinheiro", "boleto": "boleto"}


def brl(centavos: int) -> str:
    """12345 -> 'R$ 123,45'."""
    sinal = "-" if centavos < 0 else ""
    reais, cent = divmod(abs(centavos), 100)
    return f"{sinal}R$ {reais:,}".replace(",", ".") + f",{cent:02d}"


def to_cents(valor: float) -> int:
    return int(round(valor * 100))


def ensure_categories(s: Session, user_id: int) -> None:
    if s.scalar(select(Category.id).where(Category.user_id == user_id).limit(1)) is None:
        s.add_all([Category(user_id=user_id, nome=c, tipo="gasto") for c in PADRAO_GASTO]
                  + [Category(user_id=user_id, nome=c, tipo="receita") for c in PADRAO_RECEITA])
        s.flush()


def categories(s: Session, user_id: int, tipo: str | None = None) -> list[Category]:
    ensure_categories(s, user_id)
    q = select(Category).where(Category.user_id == user_id, Category.arquivada.is_(False)).order_by(Category.tipo, Category.id)
    if tipo:
        q = q.where(Category.tipo == tipo)
    return list(s.scalars(q))


def find_category(s: Session, user_id: int, nome: str | None, tipo: str) -> Category | None:
    alvo = normalize(nome)
    return next((c for c in categories(s, user_id, tipo) if normalize(c.nome) == alvo), None) if alvo else None


def resolve_category(s: Session, user_id: int, nome: str | None, tipo: str) -> Category:
    """Categoria pelo nome; se não existir, cai em 'Outros' / 'Outras receitas' (não cria sozinho)."""
    return find_category(s, user_id, nome, tipo) or find_category(s, user_id, "Outros" if tipo == "gasto" else "Outras receitas", tipo) \
        or categories(s, user_id, tipo)[-1]


def create_category(s: Session, user_id: int, nome: str, tipo: str = "gasto") -> str:
    if find_category(s, user_id, nome, tipo):
        return f"A categoria {nome} já existe."
    s.add(Category(user_id=user_id, nome=nome.strip().capitalize() if nome.islower() else nome.strip(), tipo=tipo))
    s.flush()
    return f"Categoria criada: {nome.strip()} ({tipo})."


def rename_category(s: Session, user_id: int, nome: str, novo: str) -> str:
    c = find_category(s, user_id, nome, "gasto") or find_category(s, user_id, nome, "receita")
    if c is None:
        return f"Não achei a categoria {nome}. Mande /categorias para ver a lista."
    antigo, c.nome = c.nome, novo.strip()
    return f"Categoria renomeada: {antigo} → {c.nome}. Os lançamentos antigos acompanham."


def list_categories(s: Session, user_id: int) -> str:
    g = ", ".join(c.nome for c in categories(s, user_id, "gasto"))
    r = ", ".join(c.nome for c in categories(s, user_id, "receita"))
    return (f"Gastos: {g}\nReceitas: {r}\n\n"
            "Para criar: \"cria a categoria Pets\". Para renomear: \"renomeia Delivery para iFood\".\n"
            "Para corrigir o último gasto: \"o último gasto foi Mercado\".")


def build(s: Session, user_id: int, event_id: int, quando: datetime, tipo: str, valor: float, descricao: str,
          categoria: str | None, forma_pagamento: str | None, origem: str = "manual") -> Transaction:
    cat = resolve_category(s, user_id, categoria, tipo)
    return Transaction(user_id=user_id, event_id=event_id, ocorrido_em=quando, valor_centavos=to_cents(valor),
                       direcao="saida" if tipo == "gasto" else "entrada", descricao=descricao, category_id=cat.id,
                       forma_pagamento=forma_pagamento, origem=origem)


def format_transaction(s: Session, t: Transaction) -> str:
    cat = s.get(Category, t.category_id)
    pag = f" ({PAGAMENTO.get(t.forma_pagamento, t.forma_pagamento)})" if t.forma_pagamento else ""
    rotulo = "Gasto" if t.direcao == "saida" else "Receita"
    return f"• {rotulo} {brl(t.valor_centavos)} · {cat.nome if cat else '?'} · {t.descricao}{pag}"


@dataclass
class Linha:
    categoria: str
    centavos: int


def total(s: Session, user_id: int, inicio: datetime, fim: datetime, direcao: str = "saida", categoria_id: int | None = None) -> int:
    q = select(func.coalesce(func.sum(Transaction.valor_centavos), 0)).where(
        Transaction.user_id == user_id, Transaction.deleted_at.is_(None), Transaction.direcao == direcao,
        Transaction.ocorrido_em >= inicio, Transaction.ocorrido_em < fim)
    if categoria_id is not None:
        q = q.where(Transaction.category_id == categoria_id)
    return int(s.scalar(q) or 0)


def by_category(s: Session, user_id: int, inicio: datetime, fim: datetime, direcao: str = "saida") -> dict[str, int]:
    rows = s.execute(
        select(Category.nome, func.sum(Transaction.valor_centavos))
        .join(Category, Category.id == Transaction.category_id)
        .where(Transaction.user_id == user_id, Transaction.deleted_at.is_(None), Transaction.direcao == direcao,
               Transaction.ocorrido_em >= inicio, Transaction.ocorrido_em < fim)
        .group_by(Category.nome)
    ).all()
    return {nome: int(v) for nome, v in rows}


def transactions(s: Session, user_id: int, inicio: datetime, fim: datetime) -> list[Transaction]:
    return list(s.scalars(select(Transaction).where(
        Transaction.user_id == user_id, Transaction.deleted_at.is_(None),
        Transaction.ocorrido_em >= inicio, Transaction.ocorrido_em < fim).order_by(Transaction.ocorrido_em)))


def pct(atual: int, anterior: int) -> str:
    if anterior == 0:
        return "sem base no período anterior" if atual else "igual"
    v = (atual - anterior) / anterior * 100
    return f"{'+' if v > 0 else ''}{v:.0f}%"
