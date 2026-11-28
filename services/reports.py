"""Resumos por período: nutrição (semana) e finanças (mês). Números calculados aqui, sem IA."""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from repo.db import current_diet
from repo.models import Activity, FoodItem, Transaction, User, Weight
from services import activity as atv
from services import finance as fin
from services import nutrition as nut
from services.tempo import MESES, day_bounds_utc, previous_period, range_utc, to_local

KCAL_POR_KG = 7700  # aproximação usual: ~7.700 kcal de excesso ≈ 1 kg de gordura

DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def _dias_nutricao(s: Session, user: User, inicio: date, fim: date) -> list[dict]:
    dias = []
    d = inicio
    while d < fim:
        ini_utc, fim_utc = day_bounds_utc(d)
        t = nut.day_totals(s, user.id, ini_utc, fim_utc)
        a = atv.total(s, user.id, ini_utc, fim_utc)
        meta = current_diet(s, user.id, fim_utc)
        if t.kcal or a:
            dias.append({"dia": d, "kcal": t.kcal, "atividade": a, "meta": meta.kcal_meta if meta else None,
                         "proteina": t.proteina_g})
        d += timedelta(days=1)
    return dias


def nutrition_period(s: Session, user: User, inicio: date, fim: date, rotulo: str, comparar: bool = True) -> str:
    dias = _dias_nutricao(s, user, inicio, fim)
    if not dias:
        return f"Sem refeições registradas em {rotulo}."
    com_meta = [d for d in dias if d["meta"]]
    linhas = [f"Nutrição · {rotulo} ({inicio:%d/%m} a {fim - timedelta(days=1):%d/%m}) · {len(dias)} dia(s) com registro", ""]
    for d in dias:
        liquido = d["kcal"] - d["atividade"]
        meta = f" · meta {nut.n(d['meta'])} ({nut.situacao(liquido - d['meta'])})" if d["meta"] else ""
        treino = f" − treino {nut.n(d['atividade'])}" if d["atividade"] else ""
        linhas.append(f"{DIAS[d['dia'].weekday()]} {d['dia']:%d/%m}: {nut.n(d['kcal'])}{treino}{meta}")

    if com_meta:
        dif = sum(d["kcal"] - d["atividade"] - d["meta"] for d in com_meta)
        linhas += ["", f"Saldo acumulado vs. meta: {'+' if dif > 0 else ''}{nut.n(dif)} kcal"]
        kg = dif / KCAL_POR_KG
        if dif > 0:
            linhas.append(f"≈ {kg:.2f} kg a mais (aproximação: 7.700 kcal ≈ 1 kg)".replace(".", ","))
        else:
            linhas.append(f"≈ {-kg:.2f} kg abaixo da meta (aproximação: 7.700 kcal ≈ 1 kg)".replace(".", ","))
        piores = sorted((d for d in com_meta if d["kcal"] - d["atividade"] > d["meta"]),
                        key=lambda d: d["kcal"] - d["atividade"] - d["meta"], reverse=True)[:3]
        if piores:
            linhas.append("Dias que mais passaram: " + ", ".join(
                f"{DIAS[d['dia'].weekday()]} (+{nut.n(d['kcal'] - d['atividade'] - d['meta'])})" for d in piores))

    ini_utc, fim_utc = range_utc(inicio, fim)
    top = s.execute(
        select(FoodItem.nome, func.sum(FoodItem.kcal)).where(
            FoodItem.user_id == user.id, FoodItem.deleted_at.is_(None),
            FoodItem.consumido_em >= ini_utc, FoodItem.consumido_em < fim_utc)
        .group_by(FoodItem.nome).order_by(func.sum(FoodItem.kcal).desc()).limit(5)).all()
    if top:
        linhas += ["", "O que mais somou calorias: " + ", ".join(f"{nome} ({nut.n(k)})" for nome, k in top)]

    acts = s.execute(
        select(Activity.tipo, func.count(), func.sum(Activity.duracao_min), func.sum(Activity.kcal)).where(
            Activity.user_id == user.id, Activity.deleted_at.is_(None),
            Activity.feito_em >= ini_utc, Activity.feito_em < fim_utc).group_by(Activity.tipo)).all()
    if acts:
        linhas.append("Atividades: " + ", ".join(
            f"{atv.NOME.get(t, t)} {q}x/{nut.n(m)} min (−{nut.n(k)} kcal)" for t, q, m, k in acts))

    if comparar:
        p_ini, p_fim = previous_period(inicio, fim)
        ant = _dias_nutricao(s, user, p_ini, p_fim)
        if ant:
            media = sum(d["kcal"] for d in dias) / len(dias)
            media_ant = sum(d["kcal"] for d in ant) / len(ant)
            linhas.append(f"Média por dia registrado: {nut.n(media)} kcal (período anterior: {nut.n(media_ant)}, "
                          f"{'+' if media >= media_ant else ''}{nut.n(media - media_ant)})")

    pesos = list(s.scalars(select(Weight).where(
        Weight.user_id == user.id, Weight.deleted_at.is_(None), Weight.medido_em < fim_utc).order_by(Weight.medido_em)))
    no_periodo = [p for p in pesos if p.medido_em >= ini_utc]
    if no_periodo:
        base = ([p for p in pesos if p.medido_em < ini_utc] or no_periodo)[-1]
        ult = no_periodo[-1]
        dif = ult.kg - base.kg
        linhas.append(f"Peso: {ult.kg:.1f} kg em {to_local(ult.medido_em):%d/%m} "
                      f"({'+' if dif > 0 else ''}{dif:.1f} kg desde {to_local(base.medido_em):%d/%m})".replace(".", ","))
    return "\n".join(linhas)


def finance_query(s: Session, user: User, inicio: date, fim: date, rotulo: str,
                  categoria: str | None, comparar: bool) -> str:
    ini_utc, fim_utc = range_utc(inicio, fim)
    p_ini, p_fim = previous_period(inicio, fim)
    pi_utc, pf_utc = range_utc(p_ini, p_fim)
    rot_ant = MESES[p_ini.month - 1] if p_ini.day == 1 and (p_fim - p_ini).days > 7 else "período anterior"
    if categoria:
        cat = fin.find_category(s, user.id, categoria, "gasto") or fin.find_category(s, user.id, categoria, "receita")
        if cat is None:
            return f"Não achei a categoria {categoria}. Mande /categorias para ver a lista."
        direcao = "saida" if cat.tipo == "gasto" else "entrada"
        v = fin.total(s, user.id, ini_utc, fim_utc, direcao, cat.id)
        txt = f"{cat.nome} em {rotulo}: {fin.brl(v)}"
        if comparar:
            va = fin.total(s, user.id, pi_utc, pf_utc, direcao, cat.id)
            txt += f"\n{rot_ant.capitalize()}: {fin.brl(va)} ({fin.pct(v, va)})"
        return txt
    gasto = fin.total(s, user.id, ini_utc, fim_utc)
    receita = fin.total(s, user.id, ini_utc, fim_utc, "entrada")
    txt = f"Em {rotulo}: gastos {fin.brl(gasto)} · receitas {fin.brl(receita)}"
    if comparar:
        ga = fin.total(s, user.id, pi_utc, pf_utc)
        txt += f"\nGastos em {rot_ant}: {fin.brl(ga)} ({fin.pct(gasto, ga)})"
    cats = sorted(fin.by_category(s, user.id, ini_utc, fim_utc).items(), key=lambda x: -x[1])
    if cats:
        txt += "\n\n" + "\n".join(f"{c}: {fin.brl(v)}" for c, v in cats)
    return txt


def finance_month(s: Session, user: User, mes: date) -> str:
    """Resumo mensal completo (mes = primeiro dia do mês)."""
    from services.tempo import next_month, prev_month
    fim = next_month(mes)
    ini_utc, fim_utc = range_utc(mes, fim)
    ant = prev_month(mes)
    ai_utc, af_utc = range_utc(ant, mes)
    nome, nome_ant = MESES[mes.month - 1], MESES[ant.month - 1]
    gasto, receita = fin.total(s, user.id, ini_utc, fim_utc), fin.total(s, user.id, ini_utc, fim_utc, "entrada")
    if not gasto and not receita:
        return f"Finanças · {nome}: nenhum lançamento registrado."
    gasto_ant = fin.total(s, user.id, ai_utc, af_utc)
    linhas = [f"Finanças · {nome}/{mes.year}",
              f"Gastos: {fin.brl(gasto)} ({nome_ant}: {fin.brl(gasto_ant)}, {fin.pct(gasto, gasto_ant)})",
              f"Receitas: {fin.brl(receita)} · Saldo: {fin.brl(receita - gasto)}", "", "Por categoria:"]
    atual, anterior = fin.by_category(s, user.id, ini_utc, fim_utc), fin.by_category(s, user.id, ai_utc, af_utc)
    for c, v in sorted(atual.items(), key=lambda x: -x[1]):
        linhas.append(f"{c}: {fin.brl(v)} ({fin.pct(v, anterior.get(c, 0))})")
    aumentos = sorted(((c, v - anterior.get(c, 0)) for c, v in atual.items() if v > anterior.get(c, 0) and anterior.get(c)),
                      key=lambda x: -x[1])[:3]
    if aumentos:
        linhas += ["", "Onde mais aumentou: " + ", ".join(f"{c} (+{fin.brl(d)})" for c, d in aumentos)]
    maiores = sorted((t for t in fin.transactions(s, user.id, ini_utc, fim_utc) if t.direcao == "saida"),
                     key=lambda t: -t.valor_centavos)[:5]
    linhas += ["", "Maiores gastos:"] + [f"{to_local(t.ocorrido_em):%d/%m} {t.descricao}: {fin.brl(t.valor_centavos)}" for t in maiores]
    rec = recurring(s, user, mes)
    if rec:
        linhas += ["", "Gastos recorrentes: " + ", ".join(f"{d} (~{fin.brl(v)})" for d, v in rec)]
    return "\n".join(linhas)


def recurring(s: Session, user: User, mes: date) -> list[tuple[str, int]]:
    """Descrições de gasto que aparecem neste mês e em pelo menos um dos dois anteriores."""
    from services.tempo import next_month, prev_month
    meses = [mes, prev_month(mes), prev_month(prev_month(mes))]
    por_mes = []
    for m in meses:
        i, f = range_utc(m, next_month(m))
        por_mes.append({nut.normalize(t.descricao): t for t in fin.transactions(s, user.id, i, f) if t.direcao == "saida"})
    out = []
    for chave, t in por_mes[0].items():
        if chave and any(chave in outros for outros in por_mes[1:]):
            out.append((t.descricao, t.valor_centavos))
    return sorted(out, key=lambda x: -x[1])[:8]
