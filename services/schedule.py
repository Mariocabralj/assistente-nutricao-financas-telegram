"""Quais resumos automáticos estão devidos. Roda a cada 30 min; envia uma vez só, mesmo se o servidor reiniciar.

- Semanal (nutrição): domingo 21h, cobre segunda a domingo.
- Mensal (finanças): dia 1 às 8h, cobre o mês anterior.
Só conta horários depois do cadastro do usuário (não manda resumo de antes de ele existir).
"""
from datetime import datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from config import TZ
from repo.models import SummarySent, User
from services import reports
from services.tempo import MESES, next_month, prev_month, to_local

HORA_SEMANAL = time(21, 0)
HORA_MENSAL = time(8, 0)


def _sent(s: Session, user_id: int, chave: str) -> bool:
    return s.scalar(select(SummarySent.id).where(SummarySent.user_id == user_id, SummarySent.chave == chave)) is not None


def due(s: Session, user: User, agora: datetime) -> list[tuple[str, str]]:
    """Lista (chave, texto) dos resumos que já deveriam ter saído e ainda não saíram."""
    criado = to_local(user.criado_em)
    out = []

    domingo = agora.date() - timedelta(days=(agora.weekday() + 1) % 7)
    marco = datetime.combine(domingo, HORA_SEMANAL, TZ)
    if marco > agora:
        domingo -= timedelta(days=7)
        marco -= timedelta(days=7)
    chave = f"semana:{domingo.isoformat()}"
    if marco >= criado and not _sent(s, user.id, chave):
        texto = reports.nutrition_period(s, user, domingo - timedelta(days=6), domingo + timedelta(days=1), "a semana")
        out.append((chave, "Resumo da semana\n\n" + texto))

    primeiro = agora.date().replace(day=1)
    marco = datetime.combine(primeiro, HORA_MENSAL, TZ)
    if marco > agora:
        primeiro = prev_month(primeiro)
        marco = datetime.combine(primeiro, HORA_MENSAL, TZ)
    mes = prev_month(primeiro)
    chave = f"mes:{mes:%Y-%m}"
    if marco >= criado and not _sent(s, user.id, chave):
        out.append((chave, f"Resumo de {MESES[mes.month - 1]}\n\n" + reports.finance_month(s, user, mes)))
    return out


def mark_sent(s: Session, user: User, chave: str) -> None:
    s.add(SummarySent(user_id=user.id, chave=chave))
    s.flush()
