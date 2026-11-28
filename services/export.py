"""/exportar: os dados do usuário em CSV (um arquivo por tipo), no fuso configurado."""
import csv
import io

from sqlalchemy import select
from sqlalchemy.orm import Session

from repo.models import Activity, Category, FoodItem, Transaction, User, Weight
from services.tempo import to_local


def _csv(cabecalho: list[str], linhas: list[list]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")  # ; abre direto no Excel em português
    w.writerow(cabecalho)
    w.writerows(linhas)
    return buf.getvalue().encode("utf-8-sig")


def export_all(s: Session, user: User) -> dict[str, bytes]:
    def vivos(cls, campo):
        return list(s.scalars(select(cls).where(cls.user_id == user.id, cls.deleted_at.is_(None)).order_by(campo)))

    def dt(x):
        return to_local(x).strftime("%d/%m/%Y %H:%M")

    def br(x):
        return f"{x:.1f}".replace(".", ",") if x is not None else ""

    cats = {c.id: c.nome for c in s.scalars(select(Category).where(Category.user_id == user.id))}
    return {
        "refeicoes.csv": _csv(["data", "refeicao", "alimento", "marca", "quantidade", "unidade", "kcal", "proteina_g",
                               "carbo_g", "gordura_g", "fonte", "confianca"],
                              [[dt(i.consumido_em), i.refeicao or "", i.nome, i.marca or "", br(i.quantidade), i.unidade,
                                br(i.kcal), br(i.proteina_g), br(i.carbo_g), br(i.gordura_g), i.fonte, i.confianca]
                               for i in vivos(FoodItem, FoodItem.consumido_em)]),
        "atividades.csv": _csv(["data", "atividade", "minutos", "intensidade", "met", "peso_kg", "kcal"],
                               [[dt(a.feito_em), a.descricao, br(a.duracao_min), a.intensidade, br(a.met), br(a.peso_usado_kg), br(a.kcal)]
                                for a in vivos(Activity, Activity.feito_em)]),
        "financas.csv": _csv(["data", "tipo", "valor", "categoria", "descricao", "pagamento", "origem"],
                             [[dt(t.ocorrido_em), "gasto" if t.direcao == "saida" else "receita",
                               f"{t.valor_centavos / 100:.2f}".replace(".", ","), cats.get(t.category_id, ""),
                               t.descricao, t.forma_pagamento or "", t.origem]
                              for t in vivos(Transaction, Transaction.ocorrido_em)]),
        "peso.csv": _csv(["data", "kg"], [[dt(p.medido_em), br(p.kg)] for p in vivos(Weight, Weight.medido_em)]),
    }
