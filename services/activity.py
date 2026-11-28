"""Gasto calórico de atividades pelo MET (Compendium of Physical Activities). Estimativa, não medição."""
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from repo.models import Activity
from services.nutrition import n

# MET por intensidade (leve, moderada, intensa). Valores aproximados do Compendium.
MET = {
    "jiu_jitsu": (5.3, 7.8, 10.3),
    "musculacao": (3.5, 5.0, 6.0),
    "corrida": (7.0, 9.8, 11.5),
    "caminhada": (2.8, 3.5, 5.0),
    "bicicleta": (4.0, 6.8, 10.0),
    "natacao": (5.8, 7.0, 9.8),
    "futebol": (5.0, 7.0, 10.0),
    "funcional_crossfit": (5.0, 6.5, 8.0),
    "esporte_raquete": (5.0, 7.3, 8.0),
    "danca": (4.0, 5.0, 7.0),
    "yoga_pilates": (2.5, 3.0, 4.0),
    "outro": (3.0, 4.5, 6.0),
}
NIVEL = {"leve": 0, "moderada": 1, "intensa": 2}
NOME = {
    "jiu_jitsu": "Jiu-jitsu", "musculacao": "Musculação", "corrida": "Corrida", "caminhada": "Caminhada",
    "bicicleta": "Bicicleta", "natacao": "Natação", "futebol": "Futebol", "funcional_crossfit": "Funcional/crossfit",
    "esporte_raquete": "Esporte de raquete", "danca": "Dança", "yoga_pilates": "Yoga/pilates", "outro": "Atividade",
}


def met_for(tipo: str, intensidade: str | None) -> float:
    return MET.get(tipo, MET["outro"])[NIVEL.get(intensidade or "moderada", 1)]


def kcal(met: float, peso_kg: float, duracao_min: float) -> float:
    """(MET − 1) × peso × horas. Desconta o gasto de repouso, que já está dentro da meta da dieta."""
    return max(met - 1, 0) * peso_kg * duracao_min / 60


def build(user_id: int, event_id: int, feito_em: datetime, tipo: str, descricao: str,
          duracao_min: float, intensidade: str | None, peso_kg: float) -> Activity:
    m = met_for(tipo, intensidade)
    return Activity(user_id=user_id, event_id=event_id, feito_em=feito_em, tipo=tipo, descricao=descricao,
                    duracao_min=duracao_min, intensidade=intensidade or "moderada", met=m,
                    peso_usado_kg=peso_kg, kcal=kcal(m, peso_kg, duracao_min))


def format_activity(a: Activity) -> str:
    nome = a.descricao or NOME.get(a.tipo, a.tipo)
    return (f"• {nome} {n(a.duracao_min)} min ({a.intensidade}): −{n(a.kcal)} kcal "
            f"· estimativa MET {str(a.met).replace('.', ',')} × {str(round(a.peso_usado_kg, 1)).replace('.', ',')} kg")


def total(s: Session, user_id: int, inicio_utc: datetime, fim_utc: datetime) -> float:
    return s.scalar(select(func.coalesce(func.sum(Activity.kcal), 0)).where(
        Activity.user_id == user_id, Activity.deleted_at.is_(None),
        Activity.feito_em >= inicio_utc, Activity.feito_em < fim_utc)) or 0
