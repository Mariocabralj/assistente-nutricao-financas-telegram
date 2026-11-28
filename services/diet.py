"""Dieta (versões, refeições, 'o que eu como agora?') e peso. Python puro, testado."""
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from diet_reader import DietaExtraida
from repo.db import current_diet
from repo.models import DietMeal, DietVersion, PendingDiet, User, Weight, utcnow
from services.nutrition import n
from services.tempo import HORA_PADRAO, to_local

NOME_TIPO = {
    "cafe_da_manha": "Café da manhã", "lanche_da_manha": "Lanche da manhã", "almoco": "Almoço",
    "lanche_da_tarde": "Lanche da tarde", "jantar": "Jantar", "ceia": "Ceia", "lanche": "Lanche",
    "pre_treino": "Pré-treino", "pos_treino": "Pós-treino",
}


def group_options(refeicoes: list) -> dict[str, list]:
    """Opções da mesma refeição ficam juntas: no dia se escolhe UMA por refeição."""
    grupos: dict[str, list] = {}
    for r in refeicoes:
        grupos.setdefault(r.tipo, []).append(r)
    return grupos


def format_group(opcoes: list, com_kcal: bool = True) -> str:
    base = opcoes[0]
    hora = f" ({base.horario})" if base.horario else ""
    titulo = NOME_TIPO.get(base.tipo, base.nome)
    if len(opcoes) == 1:
        kc = f" · ~{n(base.kcal_estimado)} kcal" if com_kcal and base.kcal_estimado else ""
        return f"{titulo}{hora}{kc}\n{base.itens.strip()}"
    partes = [f"{titulo}{hora} · escolha 1 de {len(opcoes)} opções"]
    for i, o in enumerate(opcoes, 1):
        nome = f" ({o.nome})" if o.nome and o.nome != titulo else ""
        kc = f" · ~{n(o.kcal_estimado)} kcal" if com_kcal and o.kcal_estimado else ""
        partes.append(f"Opção {i}{nome}{kc}:\n{o.itens.strip()}")
    return "\n".join(partes)


def meta_from(d: DietaExtraida) -> tuple[float | None, str]:
    """Meta diária: a escrita no PDF; se não houver, soma UMA opção (a primeira) de cada refeição."""
    if d.meta_kcal_informada:
        return d.meta_kcal_informada, "informada"
    kcals = [ops[0].kcal_estimado for ops in group_options(d.refeicoes).values() if ops[0].kcal_estimado]
    return (sum(kcals), "estimada") if kcals else (None, "estimada")


def format_extracted(d: DietaExtraida) -> str:
    kcal, origem = meta_from(d)
    if kcal is None:
        linha_meta = "Meta: não encontrei calorias no documento nem consegui estimar pelas refeições."
    else:
        macros = " ".join(f"{r} {n(v)}g" for r, v in (("P", d.proteina_g), ("C", d.carbo_g), ("G", d.gordura_g)) if v)
        nota = ("escrita no PDF" if origem == "informada"
                else "não está escrita no PDF; somei uma opção de cada refeição, é aproximada")
        linha_meta = f"Meta: {n(kcal)} kcal/dia {macros}".rstrip() + f" ({nota})"
    linhas = ["Entendi assim a sua dieta:", linha_meta, ""]
    for ops in group_options(d.refeicoes).values():
        linhas.append(format_group(ops) + "\n")
    if d.observacoes:
        linhas.append(f"Observações: {d.observacoes}")
    if d.peso_kg_no_documento:
        linhas.append(f"Peso no documento: {str(d.peso_kg_no_documento).replace('.', ',')} kg")
    linhas.append("\nEstá certo? Se confirmar, ela vira a sua meta a partir de agora.")
    return "\n".join(linhas)


def save_pending(s: Session, user: User, d: DietaExtraida, arquivo: str | None) -> PendingDiet:
    for p in s.scalars(select(PendingDiet).where(PendingDiet.user_id == user.id)):
        s.delete(p)
    p = PendingDiet(user_id=user.id, dados=d.model_dump(), arquivo=arquivo)
    s.add(p)
    s.flush()
    return p


def confirm(s: Session, user: User, pending_id: int) -> str:
    p = s.get(PendingDiet, pending_id)
    if p is None or p.user_id != user.id:
        return "Essa leitura de dieta expirou. Mande o PDF de novo."
    d = DietaExtraida.model_validate(p.dados)
    kcal, origem = meta_from(d)
    if kcal is None:
        return "Não dá para cadastrar sem uma meta de calorias. Confira o PDF com o nutricionista."
    v = DietVersion(
        user_id=user.id, inicio_em=utcnow(), kcal_meta=kcal, proteina_g=d.proteina_g, carbo_g=d.carbo_g,
        gordura_g=d.gordura_g, arquivo_origem=p.arquivo, meta_origem=origem, observacoes=d.observacoes,
    )
    s.add(v)
    s.flush()
    for i, r in enumerate(d.refeicoes):
        s.add(DietMeal(diet_version_id=v.id, user_id=user.id, ordem=i, tipo=r.tipo, nome=r.nome,
                       horario=r.horario, itens=r.itens.strip(), kcal_estimado=r.kcal_estimado))
    if d.peso_kg_no_documento and user.peso_atual_kg is None:
        user.peso_atual_kg = d.peso_kg_no_documento
    s.delete(p)
    s.flush()
    return f"Dieta cadastrada. Meta: {n(kcal)} kcal/dia. A versão anterior ficou no histórico."


def cancel(s: Session, user: User, pending_id: int) -> str:
    p = s.get(PendingDiet, pending_id)
    if p is not None and p.user_id == user.id:
        s.delete(p)
    return "Ok, não cadastrei. A dieta anterior continua valendo."


def _meals(s: Session, version: DietVersion) -> list[DietMeal]:
    return list(s.scalars(select(DietMeal).where(DietMeal.diet_version_id == version.id).order_by(DietMeal.ordem)))


def format_current(s: Session, user: User) -> str:
    v = current_diet(s, user.id, utcnow())
    if v is None:
        return "Nenhuma dieta cadastrada. Me mande o PDF do nutricionista."
    macros = " ".join(f"{r} {n(x)}g" for r, x in (("P", v.proteina_g), ("C", v.carbo_g), ("G", v.gordura_g)) if x)
    origem = " (estimada pela soma das refeições)" if v.meta_origem == "estimada" else ""
    linhas = [f"Dieta vigente desde {to_local(v.inicio_em):%d/%m/%Y}", f"Meta: {n(v.kcal_meta)} kcal/dia {macros}{origem}".rstrip(), ""]
    for ops in group_options(_meals(s, v)).values():
        linhas.append(format_group(ops, com_kcal=False) + "\n")
    if v.observacoes:
        linhas.append(f"Observações: {v.observacoes}")
    return "\n".join(linhas).rstrip()


def meal_for(s: Session, user: User, tipo: str | None, agora_local: datetime) -> str:
    """Responde 'o que eu deveria comer (no almoço)?' só com o que está na dieta."""
    v = current_diet(s, user.id, utcnow())
    meals = _meals(s, v) if v else []
    if not meals:
        return "Ainda não tenho as refeições da sua dieta. Me mande o PDF do nutricionista."
    grupos = group_options(meals)
    if tipo:
        if tipo not in grupos:
            return (f"Sua dieta não tem {NOME_TIPO.get(tipo, tipo).lower()}. Refeições: "
                    + ", ".join(NOME_TIPO.get(t, t) for t in grupos) + ".")
    else:  # sem refeição dita: a próxima pelo horário padrão (com 1h de tolerância para a que está acontecendo)
        limite = (agora_local - timedelta(hours=1)).time()
        proximas = [t for t in grupos if HORA_PADRAO.get(t, time(23, 59)) >= limite]
        tipo = (proximas or list(grupos))[0]
    return "Pela sua dieta:\n" + format_group(grupos[tipo], com_kcal=False)


def register_weight(s: Session, user: User, kg: float, agora_utc: datetime) -> str:
    anterior = s.scalar(select(Weight).where(Weight.user_id == user.id, Weight.deleted_at.is_(None))
                        .order_by(Weight.medido_em.desc()).limit(1))
    s.add(Weight(user_id=user.id, medido_em=agora_utc, kg=kg))
    user.peso_atual_kg = kg
    s.flush()
    txt = f"Peso registrado: {kg:.1f} kg".replace(".", ",")
    if anterior:
        dif = kg - anterior.kg
        sinal = "+" if dif > 0 else ""
        txt += f" ({sinal}{dif:.1f} kg desde {to_local(anterior.medido_em):%d/%m})".replace(".", ",")
    return txt


def weight_history(s: Session, user: User, limite: int = 8) -> str:
    pesos = list(s.scalars(select(Weight).where(Weight.user_id == user.id, Weight.deleted_at.is_(None))
                           .order_by(Weight.medido_em.desc()).limit(limite)))
    if not pesos:
        return "Nenhum peso registrado. Mande /peso 92,4 ou \"pesei 92,4 hoje\"."
    linhas = ["Últimos pesos:"] + [f"{to_local(p.medido_em):%d/%m}: {p.kg:.1f} kg".replace(".", ",") for p in pesos]
    if len(pesos) > 1:
        dif = pesos[0].kg - pesos[-1].kg
        linhas.append(f"Variação no período: {'+' if dif > 0 else ''}{dif:.1f} kg".replace(".", ","))
    return "\n".join(linhas)
