"""Orquestra uma mensagem: interpreta, pergunta se faltar algo, grava e monta a resposta.

Não conhece o Telegram: recebe texto e devolve texto. Por isso dá para testar o fluxo inteiro sem bot.
"""
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

import config
from interpreter import Interpretacao
from repo.db import current_diet
from repo.models import Activity, DietVersion, Event, FoodItem, PendingQuestion, Transaction, User, utcnow
from services import activity as atv
from services import diet, reports
from services import finance as fin
from services import nutrition as nut
from services.tempo import MESES, day_bounds_utc, next_month, period, range_utc, resolve_when, to_utc_naive

PENDENTE_VALIDADE = timedelta(hours=2)

AJUDA = """Me conte do jeito que falaria com alguém (texto, áudio ou foto):
"almocei 2 colheres de arroz, 1 concha de feijão e 1 filé de frango"
"treinei jiu-jitsu 1h30"
"gastei 37 no iFood numa pizza" (registra a comida e o gasto)
"paguei 120 de mercado no débito"

Se faltar algo, eu pergunto antes de registrar.
Corrigir: "na verdade foram 3 fatias", "foi no crédito".

Perguntas: "quanto passei da dieta essa semana?", "quanto gastei com delivery esse mês comparado ao passado?", "o que eu como no almoço?"
Dieta: mande o PDF do nutricionista. Extrato do Nubank: mande o PDF que eu confiro com o que você registrou.

/hoje · dia vs. meta
/semana · nutrição da semana
/mes · finanças do mês
/dieta · dieta vigente
/peso · histórico (ou /peso 92,4)
/categorias · suas categorias
/exportar · seus dados em CSV
/desfazer · apaga o último registro (ou cancela a pergunta pendente)"""

Interpret = Callable[..., Interpretacao]


def ensure_diet(s: Session, user: User) -> None:
    """Meta provisória do .env, só se o usuário nunca cadastrou dieta."""
    if config.META_KCAL and s.scalar(select(DietVersion.id).where(DietVersion.user_id == user.id).limit(1)) is None:
        s.add(DietVersion(
            user_id=user.id, inicio_em=datetime(2000, 1, 1), kcal_meta=config.META_KCAL,
            proteina_g=config.META_PROTEINA_G, carbo_g=config.META_CARBO_G, gordura_g=config.META_GORDURA_G,
            arquivo_origem=".env (meta provisória)", meta_origem="env",
        ))
        s.flush()


def _last_event(s: Session, user_id: int) -> Event | None:
    return s.scalar(select(Event).where(Event.user_id == user_id, Event.deleted_at.is_(None)).order_by(Event.id.desc()).limit(1))


def _records(s: Session, event_id: int) -> tuple[list[FoodItem], list[Activity], list[Transaction]]:
    def q(cls):
        return list(s.scalars(select(cls).where(cls.event_id == event_id, cls.deleted_at.is_(None))))
    return q(FoodItem), q(Activity), q(Transaction)


def _pending(s: Session, user_id: int) -> PendingQuestion | None:
    p = s.scalar(select(PendingQuestion).where(PendingQuestion.user_id == user_id).order_by(PendingQuestion.id.desc()).limit(1))
    if p is not None and utcnow() - p.criado_em > PENDENTE_VALIDADE:
        s.delete(p)
        return None
    return p


def _clear_pending(s: Session, user_id: int) -> None:
    for p in s.scalars(select(PendingQuestion).where(PendingQuestion.user_id == user_id)):
        s.delete(p)


def _describe_last(s: Session, ev: Event | None) -> str | None:
    if ev is None:
        return None
    comidas, acts, trans = _records(s, ev.id)
    linhas = []
    if comidas:
        linhas.append(f"Refeição: {comidas[0].refeicao or 'não informada'}")
        linhas += [f"- {nut.describe_quantity(i.quantidade, i.unidade, i.nome)}" + (f" ({i.marca})" if i.marca else "") for i in comidas]
    linhas += [f"- Atividade: {a.descricao} ({a.tipo}), {nut.n(a.duracao_min)} min, {a.intensidade}" for a in acts]
    linhas += [f"- {fin.format_transaction(s, t)[2:]}" for t in trans]
    return "\n".join(linhas) or None


def day_summary(s: Session, user: User, agora: datetime, dia=None) -> str:
    dia = dia or agora.date()
    inicio, fim = day_bounds_utc(dia)
    t = nut.day_totals(s, user.id, inicio, fim)
    return nut.format_day(t, dia, agora.date(), current_diet(s, user.id, fim), atv.total(s, user.id, inicio, fim))


def week_summary(s: Session, user: User, agora: datetime, periodo: str = "semana_atual") -> str:
    ini, fim, rotulo = period(periodo, agora.date())
    return reports.nutrition_period(s, user, ini, fim, rotulo)


def month_summary(s: Session, user: User, agora: datetime) -> str:
    return reports.finance_month(s, user, agora.date().replace(day=1))


def undo(s: Session, user: User) -> str:
    if _pending(s, user.id) is not None:
        _clear_pending(s, user.id)
        return "Cancelei a pergunta pendente. Nada foi registrado."
    ev = _last_event(s, user.id)
    if ev is None:
        return "Não há registro para desfazer."
    agora_utc = utcnow()
    ev.deleted_at = agora_utc
    comidas, acts, trans = _records(s, ev.id)
    for r in (*comidas, *acts, *trans):
        r.deleted_at = agora_utc
    nomes = [i.nome for i in comidas] + [a.descricao for a in acts] + [f"{t.descricao} {fin.brl(t.valor_centavos)}" for t in trans]
    return f"Desfeito: {', '.join(nomes) or 'registro'}."


def start_from_photo(s: Session, user: User, tipo: str, descricao: str, pergunta: str, legenda: str | None,
                     msg_id: int | None = None) -> str:
    """Foto de prato/rótulo: mostra o que viu e espera a confirmação. A resposta segue pelo handle_text."""
    _clear_pending(s, user.id)
    pergunta = pergunta or ("Confere as quantidades? Responda 'isso' ou corrija (ex.: 'foram 3 colheres de arroz')."
                            if tipo == "prato" else "Quanto você consumiu?")
    rotulo = "prato" if tipo == "prato" else "rótulo nutricional"
    conversa = (f"[Foto de {rotulo}]" + (f" Legenda: {legenda}" if legenda else "")
                + f"\nO que a foto mostra (estimativa do sistema, NÃO confirmada pelo usuário):\n{descricao}"
                + f"\nPergunta do bot: {pergunta}")
    s.add(PendingQuestion(user_id=user.id, conversa=conversa, telegram_msg_id=msg_id, tipo_entrada="foto"))
    return f"Vi na foto:\n{descricao}\n\n{pergunta}"


def _missing(interp: Interpretacao, user: User) -> str | None:
    """Rede de segurança: mesmo que o modelo esqueça de perguntar, o código não grava com informação faltando."""
    faltas = []
    comida = [i.nome for i in interp.itens if not i.quantidade or not i.unidade]
    if comida:
        faltas.append(f"quanto de {', '.join(comida)} (ex.: 2 fatias, 1 concha, 200 g)")
    faltas += [f"quanto tempo de {a.descricao}" for a in interp.atividades if not a.duracao_min]
    faltas += [f"o valor de {t.descricao}" for t in interp.transacoes if not t.valor]
    if interp.atividades and not (user.peso_atual_kg or interp.peso_kg):
        faltas.append("seu peso atual (preciso dele para calcular o gasto da atividade)")
    return ("Me diz " + "; ".join(faltas) + "?") if faltas else None


def _answer_query(s: Session, user: User, interp: Interpretacao, agora: datetime) -> str:
    c = interp.consulta
    if c is None:
        return day_summary(s, user, agora)
    if c.assunto == "nutricao":
        if c.periodo == "hoje":
            return day_summary(s, user, agora)
        ini, fim, rotulo = period(c.periodo, agora.date())
        return reports.nutrition_period(s, user, ini, fim, rotulo, comparar=True)
    periodo = "mes_atual" if c.periodo == "hoje" else c.periodo
    ini, fim, rotulo = period(periodo, agora.date())
    return reports.finance_query(s, user, ini, fim, rotulo, c.categoria, c.comparar_anterior)


def _category_op(s: Session, user: User, interp: Interpretacao) -> str:
    op = interp.categoria_op
    if op is None or op.op == "listar":
        return fin.list_categories(s, user.id)
    if op.op == "criar" and op.nome:
        return fin.create_category(s, user.id, op.nome, op.tipo or "gasto")
    if op.op == "renomear" and op.nome and op.novo_nome:
        return fin.rename_category(s, user.id, op.nome, op.novo_nome)
    return "Não entendi a mudança de categoria. Ex.: \"cria a categoria Pets\" ou \"renomeia Delivery para iFood\"."


def handle_text(
    s: Session, user: User, texto: str, agora: datetime, interpret: Interpret, lookup: nut.Lookup,
    msg_id: int | None = None, tipo_entrada: str = "texto",
) -> str:
    ensure_diet(s, user)
    pend = _pending(s, user.id)
    conversa = f"{pend.conversa}\nResposta do usuário: {texto}" if pend else texto
    ultimo = _last_event(s, user.id)
    nomes_cat = [c.nome for c in fin.categories(s, user.id)]
    interp = interpret(conversa, agora, _describe_last(s, ultimo), nomes_cat)
    tem_registro = bool(interp.itens or interp.atividades or interp.transacoes)

    if interp.acao == "desfazer":
        return undo(s, user)
    if interp.acao == "consultar":
        _clear_pending(s, user.id)
        return _answer_query(s, user, interp, agora)
    if interp.acao == "pergunta_dieta":
        return diet.meal_for(s, user, interp.refeicao, agora)
    if interp.acao == "categoria":
        _clear_pending(s, user.id)
        return _category_op(s, user, interp)
    if interp.acao == "registrar_peso" and interp.peso_kg and not tem_registro:
        _clear_pending(s, user.id)
        return diet.register_weight(s, user, interp.peso_kg, to_utc_naive(agora))
    if interp.acao == "outro" or not tem_registro:
        _clear_pending(s, user.id)
        return interp.resposta or "Não entendi. Mande /ajuda para ver exemplos."

    pergunta = interp.pergunta or _missing(interp, user)
    if pergunta:
        _clear_pending(s, user.id)
        s.add(PendingQuestion(user_id=user.id, conversa=f"{conversa}\nPergunta do bot: {pergunta}",
                              telegram_msg_id=pend.telegram_msg_id if pend else msg_id,
                              tipo_entrada=pend.tipo_entrada if pend else tipo_entrada))
        return pergunta

    extra = []
    if interp.peso_kg:  # respondeu o peso junto (ex.: pergunta de peso para a atividade)
        extra.append(diet.register_weight(s, user, interp.peso_kg, to_utc_naive(agora)))

    corrigindo = interp.acao == "corrigir_ultimo" and ultimo is not None
    if corrigindo:
        comidas, acts, trans = _records(s, ultimo.id)
        antigos = [*comidas, *acts, *trans]
        quando = (comidas[0].consumido_em if comidas else acts[0].feito_em if acts
                  else trans[0].ocorrido_em if trans else to_utc_naive(agora))
        refeicao = interp.refeicao or (comidas[0].refeicao if comidas else None)
        for r in antigos:
            r.deleted_at = utcnow()
        ev = ultimo
    else:
        q = interp.quando
        quando = to_utc_naive(resolve_when(agora, q.dias_atras, q.periodo or interp.refeicao, q.hora))
        refeicao = interp.refeicao
        ev = Event(user_id=user.id, telegram_msg_id=pend.telegram_msg_id if pend else msg_id,
                   texto_original=conversa, tipo_entrada=pend.tipo_entrada if pend else tipo_entrada)
        s.add(ev)
        s.flush()

    comidas = []
    for it in interp.itens:
        if it.kcal_por_unidade_informado:
            f = nut.apply_user_kcal(s, user.id, it.nome, it.marca, it.unidade, it.kcal_por_unidade_informado, lookup)
        else:
            f, _ = nut.get_facts(s, user.id, it.nome, it.marca, it.unidade, lookup)
        comidas.append(nut.build_food_item(user.id, ev.id, quando, refeicao, it.nome, it.marca, it.quantidade, it.unidade, f))
    acts = [atv.build(user.id, ev.id, quando, a.tipo, a.descricao, a.duracao_min, a.intensidade, user.peso_atual_kg)
            for a in interp.atividades]
    trans = [fin.build(s, user.id, ev.id, quando, t.tipo, t.valor, t.descricao, t.categoria, t.forma_pagamento)
             for t in interp.transacoes]
    s.add_all([*comidas, *acts, *trans])
    s.flush()
    _clear_pending(s, user.id)

    linhas = ["Corrigido:" if corrigindo else "Registrei:"]
    linhas += [nut.format_item(i) for i in comidas]
    if len(comidas) > 1:
        t = nut.sum_items(comidas)
        linhas.append(f"Total da refeição: {nut.n(t.kcal)} kcal | P {nut.n(t.proteina_g)}g C {nut.n(t.carbo_g)}g G {nut.n(t.gordura_g)}g")
    linhas += [atv.format_activity(a) for a in acts]
    linhas += [fin.format_transaction(s, t) for t in trans]
    dia_local = quando.replace(tzinfo=timezone.utc).astimezone(config.TZ).date()
    if comidas or acts:
        linhas += ["", day_summary(s, user, agora, dia_local)]
    if trans:
        mes = dia_local.replace(day=1)
        i, f = range_utc(mes, next_month(mes))
        linhas += ["", f"Gastos em {MESES[mes.month - 1]}: {fin.brl(fin.total(s, user.id, i, f))}"]
    return "\n".join(linhas + ([""] + extra if extra else []))
