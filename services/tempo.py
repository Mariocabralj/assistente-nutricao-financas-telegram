"""Tudo que envolve 'hoje', 'ontem à noite', virada de dia: sempre no fuso configurado (TIMEZONE)."""
from datetime import date, datetime, time, timedelta, timezone

from config import TZ

# Horário assumido quando a pessoa diz só o período ou a refeição.
HORA_PADRAO = {
    "madrugada": time(2, 0),
    "manha": time(8, 0),
    "cafe_da_manha": time(7, 30),
    "lanche_da_manha": time(10, 0),
    "almoco": time(12, 30),
    "tarde": time(16, 0),
    "lanche_da_tarde": time(16, 0),
    "jantar": time(20, 0),
    "noite": time(20, 0),
    "ceia": time(22, 30),
}


def now_local() -> datetime:
    return datetime.now(TZ)


def to_local(dt_utc_naive: datetime) -> datetime:
    return dt_utc_naive.replace(tzinfo=timezone.utc).astimezone(TZ)


def to_utc_naive(dt_local: datetime) -> datetime:
    return dt_local.astimezone(timezone.utc).replace(tzinfo=None)


def day_bounds_utc(d: date) -> tuple[datetime, datetime]:
    """Início e fim (exclusivo) do dia d no fuso local, convertidos para UTC."""
    inicio = datetime.combine(d, time(0, 0), TZ)
    return to_utc_naive(inicio), to_utc_naive(inicio + timedelta(days=1))


MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro"]


def range_utc(inicio: date, fim_exclusivo: date) -> tuple[datetime, datetime]:
    return day_bounds_utc(inicio)[0], day_bounds_utc(fim_exclusivo)[0]


def month_start(d: date) -> date:
    return d.replace(day=1)


def next_month(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def prev_month(d: date) -> date:
    return month_start(month_start(d) - timedelta(days=1))


def period(periodo: str, hoje: date) -> tuple[date, date, str]:
    """(início, fim exclusivo, rótulo) do período em dias locais. Semana = segunda a domingo."""
    seg = hoje - timedelta(days=hoje.weekday())
    if periodo == "hoje":
        return hoje, hoje + timedelta(days=1), "hoje"
    if periodo == "semana_atual":
        return seg, seg + timedelta(days=7), "esta semana"
    if periodo == "semana_passada":
        return seg - timedelta(days=7), seg, "semana passada"
    if periodo == "mes_passado":
        ini = prev_month(hoje)
        return ini, next_month(ini), MESES[ini.month - 1]
    ini = month_start(hoje)
    return ini, next_month(ini), MESES[ini.month - 1]


def previous_period(inicio: date, fim: date) -> tuple[date, date]:
    """Período anterior de mesmo tipo: semana anterior ou mês anterior."""
    if inicio.day == 1 and fim == next_month(inicio):
        ini = prev_month(inicio)
        return ini, next_month(ini)
    dias = (fim - inicio).days
    return inicio - timedelta(days=dias), inicio


def resolve_when(
    agora: datetime,
    dias_atras: int = 0,
    periodo: str | None = None,
    hora: str | None = None,
) -> datetime:
    """Converte o 'quando' que o modelo extraiu numa data/hora local.

    - Sem nada: agora.
    - Hora explícita "HH:MM" vence o período.
    - Se o resultado ficar no futuro (ex.: "jantei" às 19h, jantar padrão 20h), usa agora.
    """
    dia = (agora - timedelta(days=dias_atras)).date()
    if hora:
        h, m = (int(x) for x in hora.split(":"))
        t = time(h, m)
    elif periodo in HORA_PADRAO:
        t = HORA_PADRAO[periodo]
    elif dias_atras == 0:
        return agora
    else:
        t = time(12, 0)
    resultado = datetime.combine(dia, t, TZ)
    return min(resultado, agora)
