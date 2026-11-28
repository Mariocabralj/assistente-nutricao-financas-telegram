"""Conexão com o banco. Trocar SQLite por Supabase = mudar DATABASE_URL no .env."""
import os
from datetime import datetime

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from repo.models import Base, DietVersion, User

SUPABASE_CA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "certs", "supabase-ca.crt")


def _add_missing_columns(engine) -> None:
    """Migração mínima: cria colunas novas em tabelas que já existem (nunca apaga nada)."""
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            existentes = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in existentes:
                    tipo = col.type.compile(engine.dialect)
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {tipo}'))


def normalize_url(url: str) -> str:
    """Aceita a URL do Supabase como vem (postgresql://...) e usa o driver pg8000 (Python puro)."""
    for prefixo in ("postgres://", "postgresql://"):
        if url.startswith(prefixo):
            return "postgresql+pg8000://" + url[len(prefixo):]
    return url


def make_session_factory(url: str) -> sessionmaker[Session]:
    url = normalize_url(url)
    if url.startswith("postgresql"):
        import ssl
        ctx = ssl.create_default_context()
        if os.path.exists(SUPABASE_CA):  # o Supabase assina com CA própria (baixada do painel do projeto)
            ctx.load_verify_locations(cafile=SUPABASE_CA)
        engine = create_engine(url, connect_args={"ssl_context": ctx}, pool_pre_ping=True, pool_size=3, max_overflow=2)
    else:
        engine = create_engine(url)
    Base.metadata.create_all(engine)
    _add_missing_columns(engine)
    return sessionmaker(engine, expire_on_commit=False)


def get_or_create_user(s: Session, telegram_id: int, nome: str | None = None) -> User:
    user = s.scalar(select(User).where(User.telegram_id == telegram_id))
    if user is None:
        user = User(telegram_id=telegram_id, nome=nome)
        s.add(user)
        s.flush()
    return user


def current_diet(s: Session, user_id: int, ate: datetime) -> DietVersion | None:
    """Versão da dieta vigente na data informada (UTC)."""
    return s.scalar(
        select(DietVersion)
        .where(DietVersion.user_id == user_id, DietVersion.inicio_em <= ate)
        .order_by(DietVersion.inicio_em.desc())
        .limit(1)
    )
