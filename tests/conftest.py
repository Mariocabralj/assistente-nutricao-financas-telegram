import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from repo.db import get_or_create_user, make_session_factory  # noqa: E402
from repo.models import DietVersion  # noqa: E402

# Valores de teste por unidade (não são dados nutricionais reais).
TABELA_FAKE = {
    "queijo quente": dict(kcal=300, proteina_g=14, carbo_g=30, gordura_g=13, gramas_por_unidade=110),
    "torta de banana": dict(kcal=230, proteina_g=2, carbo_g=30, gordura_g=11, gramas_por_unidade=80),
    "batata frita": dict(kcal=240, proteina_g=3, carbo_g=30, gordura_g=12, gramas_por_unidade=80),
    "pizza": dict(kcal=280, proteina_g=12, carbo_g=30, gordura_g=12, gramas_por_unidade=110),
    "cerveja": dict(kcal=150, proteina_g=1, carbo_g=12, gordura_g=0, gramas_por_unidade=350),
}


class FakeLookup:
    def __init__(self):
        self.chamadas = []

    def __call__(self, nome, marca, unidade):
        self.chamadas.append((nome, marca, unidade))
        return SimpleNamespace(**TABELA_FAKE[nome], fonte="fonte-teste", fonte_url=None, confianca="alta")


@pytest.fixture
def agora():
    return datetime(2026, 11, 28, 13, 0, tzinfo=config.TZ)  # sábado


@pytest.fixture
def s():
    factory = make_session_factory("sqlite:///:memory:")
    with factory() as session:
        yield session


@pytest.fixture
def user(s):
    u = get_or_create_user(s, 111, "Usuário Teste")
    s.add(DietVersion(user_id=u.id, inicio_em=datetime(2000, 1, 1), kcal_meta=2000,
                      proteina_g=150, carbo_g=200, gordura_g=60))
    s.flush()
    return u


@pytest.fixture
def lookup():
    return FakeLookup()
