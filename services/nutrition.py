"""Cálculos de nutrição: cache de alimentos, totais do dia e texto de confirmação. Python puro, testado."""
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from repo.models import FoodCache, FoodCacheHistory, FoodItem, utcnow

CACHE_BAIXA_VALIDADE = timedelta(days=30)  # estimativas fracas são pesquisadas de novo depois disso


def normalize(txt: str | None) -> str:
    if not txt:
        return ""
    sem_acento = unicodedata.normalize("NFKD", txt).encode("ascii", "ignore").decode()
    return " ".join(sem_acento.lower().replace("'", "").split())


def cache_key(nome: str, marca: str | None, unidade: str) -> str:
    return f"{normalize(nome)}|{normalize(marca)}|{normalize(unidade)}"


@dataclass
class Fatos:
    """Valores de UMA unidade."""
    kcal: float
    proteina_g: float
    carbo_g: float
    gordura_g: float
    gramas_por_unidade: float | None
    fonte: str
    fonte_url: str | None
    confianca: str


Lookup = Callable[[str, str | None, str], object]  # devolve algo com os campos de Fatos


def _fatos_do_cache(c: FoodCache) -> Fatos:
    return Fatos(c.kcal, c.proteina_g, c.carbo_g, c.gordura_g, c.gramas_por_unidade, c.fonte, c.fonte_url, c.confianca)


def _valores(c: FoodCache) -> dict:
    return {k: getattr(c, k) for k in ("kcal", "proteina_g", "carbo_g", "gordura_g", "gramas_por_unidade", "fonte", "fonte_url", "confianca")}


def find_cache(s: Session, user_id: int, nome: str, marca: str | None, unidade: str) -> FoodCache | None:
    """Prefere o item do próprio usuário; senão, o global."""
    return s.scalar(
        select(FoodCache)
        .where(FoodCache.chave == cache_key(nome, marca, unidade))
        .where((FoodCache.user_id == user_id) | (FoodCache.user_id.is_(None)))
        .order_by(FoodCache.user_id.is_(None))
        .limit(1)
    )


def save_cache(s: Session, user_id: int, nome: str, marca: str | None, unidade: str, f: Fatos, motivo: str) -> FoodCache:
    c = find_cache(s, user_id, nome, marca, unidade)
    if c is None:
        c = FoodCache(user_id=user_id, chave=cache_key(nome, marca, unidade), nome=nome, marca=marca, unidade=unidade)
        s.add(c)
    else:
        s.flush()
        s.add(FoodCacheHistory(user_id=user_id, food_cache_id=c.id, valores=_valores(c), motivo=motivo))
    for k, v in vars(f).items():
        setattr(c, k, v)
    c.atualizado_em = utcnow()
    s.flush()
    return c


def get_facts(s: Session, user_id: int, nome: str, marca: str | None, unidade: str, lookup: Lookup) -> tuple[Fatos, bool]:
    """Devolve (fatos por unidade, veio_do_cache). Pesquisa na web se não conhece ou se a estimativa está velha."""
    c = find_cache(s, user_id, nome, marca, unidade)
    velho_e_fraco = c is not None and c.confianca == "baixa" and utcnow() - c.atualizado_em > CACHE_BAIXA_VALIDADE
    if c is not None and not velho_e_fraco:
        c.usos += 1
        return _fatos_do_cache(c), True
    r = lookup(nome, marca, unidade)
    f = Fatos(r.kcal, r.proteina_g, r.carbo_g, r.gordura_g, r.gramas_por_unidade, r.fonte, r.fonte_url, r.confianca)
    save_cache(s, user_id, nome, marca, unidade, f, motivo="busca_web")
    return f, False


def apply_user_kcal(s: Session, user_id: int, nome: str, marca: str | None, unidade: str, kcal: float, lookup: Lookup) -> Fatos:
    """Usuário informou as kcal de uma unidade: vira a verdade no cache. Macros são reescalados na mesma proporção."""
    base, _ = get_facts(s, user_id, nome, marca, unidade, lookup)
    fator = kcal / base.kcal if base.kcal else 0
    f = Fatos(kcal, base.proteina_g * fator, base.carbo_g * fator, base.gordura_g * fator,
              base.gramas_por_unidade, "informado pelo usuário", None, "alta")
    save_cache(s, user_id, nome, marca, unidade, f, motivo="correcao_usuario")
    return f


def build_food_item(user_id: int, event_id: int, consumido_em: datetime, refeicao: str | None,
                    nome: str, marca: str | None, quantidade: float, unidade: str, f: Fatos) -> FoodItem:
    return FoodItem(
        user_id=user_id, event_id=event_id, consumido_em=consumido_em, refeicao=refeicao,
        nome=nome, marca=marca, quantidade=quantidade, unidade=unidade,
        gramas=f.gramas_por_unidade * quantidade if f.gramas_por_unidade else None,
        kcal=f.kcal * quantidade, proteina_g=f.proteina_g * quantidade,
        carbo_g=f.carbo_g * quantidade, gordura_g=f.gordura_g * quantidade,
        fonte=f.fonte, confianca=f.confianca,
    )


@dataclass
class Totais:
    kcal: float = 0
    proteina_g: float = 0
    carbo_g: float = 0
    gordura_g: float = 0


def sum_items(itens: list[FoodItem]) -> Totais:
    return Totais(
        kcal=sum(i.kcal for i in itens),
        proteina_g=sum(i.proteina_g for i in itens),
        carbo_g=sum(i.carbo_g for i in itens),
        gordura_g=sum(i.gordura_g for i in itens),
    )


def day_totals(s: Session, user_id: int, inicio_utc: datetime, fim_utc: datetime) -> Totais:
    row = s.execute(
        select(
            func.coalesce(func.sum(FoodItem.kcal), 0),
            func.coalesce(func.sum(FoodItem.proteina_g), 0),
            func.coalesce(func.sum(FoodItem.carbo_g), 0),
            func.coalesce(func.sum(FoodItem.gordura_g), 0),
        ).where(
            FoodItem.user_id == user_id,
            FoodItem.deleted_at.is_(None),
            FoodItem.consumido_em >= inicio_utc,
            FoodItem.consumido_em < fim_utc,
        )
    ).one()
    return Totais(*row)


# ---------- texto ----------

def n(x: float) -> str:
    """1234.6 -> '1.235' (padrão brasileiro, sem casas)."""
    return f"{x:,.0f}".replace(",", ".")


def qtd(x: float) -> str:
    return n(x) if float(x).is_integer() else f"{x:.1f}".replace(".", ",")


def plural(unidade: str, quantidade: float) -> str:
    """Pluraliza as palavras antes de ' de ': fatia→fatias, colher de sopa→colheres de sopa, porção pequena→porções pequenas."""
    if quantidade <= 1 or unidade in ("g", "ml", "kg", "l"):
        return unidade

    def pl(w: str) -> str:
        if w.endswith("ão"):
            return w[:-2] + "ões"
        if w.endswith(("r", "z")):
            return w + "es"
        return w if w.endswith("s") else w + "s"

    cabeca, sep, resto = unidade.partition(" de ")
    return " ".join(pl(w) for w in cabeca.split()) + sep + resto


def describe_quantity(quantidade: float, unidade: str, nome: str) -> str:
    if unidade == "unidade":
        return f"{qtd(quantidade)}× {nome}"
    return f"{qtd(quantidade)} {plural(unidade, quantidade)} de {nome}"


def format_item(i: FoodItem) -> str:
    marca = f" ({i.marca})" if i.marca else ""
    fonte = i.fonte + (", confiança baixa" if i.confianca == "baixa" else "")
    return (f"• {describe_quantity(i.quantidade, i.unidade, i.nome)}{marca}: {n(i.kcal)} kcal | "
            f"P {n(i.proteina_g)}g C {n(i.carbo_g)}g G {n(i.gordura_g)}g · {fonte}")


def situacao(dif: float) -> str:
    return f"passou {n(dif)}" if dif > 0 else f"faltam {n(-dif)}"


def format_day(t: Totais, dia: date, hoje: date, meta, atividade_kcal: float = 0) -> str:
    rotulo = "Hoje" if dia == hoje else f"Dia {dia:%d/%m}"
    if meta is None:
        return f"{rotulo}: {n(t.kcal)} kcal | P {n(t.proteina_g)}g C {n(t.carbo_g)}g G {n(t.gordura_g)}g (sem meta cadastrada)"
    linha = f"{rotulo}: {n(t.kcal)} de {n(meta.kcal_meta)} kcal ({situacao(t.kcal - meta.kcal_meta)})"
    if atividade_kcal:
        liquido = t.kcal - atividade_kcal
        linha += f"\nCom atividades (−{n(atividade_kcal)} kcal): saldo {n(liquido)}, {situacao(liquido - meta.kcal_meta)}"
    macros = []
    for rot, atual, alvo in (("P", t.proteina_g, meta.proteina_g), ("C", t.carbo_g, meta.carbo_g), ("G", t.gordura_g, meta.gordura_g)):
        macros.append(f"{rot} {n(atual)}/{n(alvo)}g" if alvo else f"{rot} {n(atual)}g")
    return linha + "\n" + " ".join(macros)
