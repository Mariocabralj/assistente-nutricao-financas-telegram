"""Tabelas do banco. Todas têm user_id. Datas em UTC (sem fuso); o fuso configurado é aplicado na leitura.

Fase 1 cria só o que usa. Atividades, peso e finanças entram nas fases 3 e 4.
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, DateTime, Float, ForeignKey, Integer, String, Text, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


@event.listens_for(Base, "before_insert", propagate=True)
@event.listens_for(Base, "before_update", propagate=True)
def _clip_strings(mapper, connection, target) -> None:
    """Corta textos maiores que a coluna (o Postgres recusaria; ex.: URL de fonte muito longa)."""
    for col in mapper.columns:
        limite = getattr(col.type, "length", None)
        valor = getattr(target, col.key, None)
        if limite and isinstance(valor, str) and len(valor) > limite:
            setattr(target, col.key, valor[:limite])


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    nome: Mapped[str | None] = mapped_column(String(100))
    peso_atual_kg: Mapped[float | None] = mapped_column(Float)
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    consentimento_em: Mapped[datetime | None] = mapped_column(DateTime)  # LGPD, fase 6


class Event(Base):
    """Uma mensagem do usuário. Tudo que nasce dela aponta para cá, e /desfazer apaga o evento inteiro."""
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    telegram_msg_id: Mapped[int | None] = mapped_column(BigInteger)
    texto_original: Mapped[str] = mapped_column(Text)
    tipo_entrada: Mapped[str] = mapped_column(String(10), default="texto")  # texto | voz
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)


class FoodItem(Base):
    __tablename__ = "food_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    consumido_em: Mapped[datetime] = mapped_column(DateTime, index=True)
    refeicao: Mapped[str | None] = mapped_column(String(30))
    nome: Mapped[str] = mapped_column(String(200))
    marca: Mapped[str | None] = mapped_column(String(100))
    quantidade: Mapped[float] = mapped_column(Float)
    unidade: Mapped[str] = mapped_column(String(40))
    gramas: Mapped[float | None] = mapped_column(Float)
    kcal: Mapped[float] = mapped_column(Float)
    proteina_g: Mapped[float] = mapped_column(Float)
    carbo_g: Mapped[float] = mapped_column(Float)
    gordura_g: Mapped[float] = mapped_column(Float)
    fonte: Mapped[str] = mapped_column(String(300))
    confianca: Mapped[str] = mapped_column(String(10))  # alta | media | baixa
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)


class FoodCache(Base):
    """O que o bot já aprendeu: valores POR UMA unidade (1 fatia, 1 unidade, 100 g...)."""
    __tablename__ = "food_cache"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)  # nulo = global
    chave: Mapped[str] = mapped_column(String(300), index=True)  # nome|marca|unidade normalizados
    nome: Mapped[str] = mapped_column(String(200))
    marca: Mapped[str | None] = mapped_column(String(100))
    unidade: Mapped[str] = mapped_column(String(40))
    gramas_por_unidade: Mapped[float | None] = mapped_column(Float)
    kcal: Mapped[float] = mapped_column(Float)
    proteina_g: Mapped[float] = mapped_column(Float)
    carbo_g: Mapped[float] = mapped_column(Float)
    gordura_g: Mapped[float] = mapped_column(Float)
    fonte: Mapped[str] = mapped_column(String(300))
    fonte_url: Mapped[str | None] = mapped_column(String(500))
    confianca: Mapped[str] = mapped_column(String(10))
    atualizado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    usos: Mapped[int] = mapped_column(Integer, default=0)


class FoodCacheHistory(Base):
    """Versão anterior de um item do cache, guardada antes de cada atualização."""
    __tablename__ = "food_cache_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    food_cache_id: Mapped[int] = mapped_column(ForeignKey("food_cache.id"), index=True)
    valores: Mapped[dict] = mapped_column(JSON)
    motivo: Mapped[str] = mapped_column(String(100))
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class DietVersion(Base):
    __tablename__ = "diet_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    inicio_em: Mapped[datetime] = mapped_column(DateTime)
    kcal_meta: Mapped[float] = mapped_column(Float)
    proteina_g: Mapped[float | None] = mapped_column(Float)
    carbo_g: Mapped[float | None] = mapped_column(Float)
    gordura_g: Mapped[float | None] = mapped_column(Float)
    arquivo_origem: Mapped[str | None] = mapped_column(String(300))
    texto_extraido: Mapped[str | None] = mapped_column(Text)
    meta_origem: Mapped[str | None] = mapped_column(String(20))  # informada | estimada | env
    observacoes: Mapped[str | None] = mapped_column(Text)


class DietMeal(Base):
    __tablename__ = "diet_meals"
    id: Mapped[int] = mapped_column(primary_key=True)
    diet_version_id: Mapped[int] = mapped_column(ForeignKey("diet_versions.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ordem: Mapped[int] = mapped_column(Integer)
    tipo: Mapped[str] = mapped_column(String(30))  # mesmo vocabulário do interpretador (almoco, jantar...)
    nome: Mapped[str] = mapped_column(String(100))  # como está no PDF
    horario: Mapped[str | None] = mapped_column(String(20))
    itens: Mapped[str] = mapped_column(Text)
    kcal_estimado: Mapped[float | None] = mapped_column(Float)


class Weight(Base):
    __tablename__ = "weights"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    medido_em: Mapped[datetime] = mapped_column(DateTime, index=True)
    kg: Mapped[float] = mapped_column(Float)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)


class PendingDiet(Base):
    """Dieta lida do PDF esperando o 'Confirmar' do usuário."""
    __tablename__ = "pending_diets"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    dados: Mapped[dict] = mapped_column(JSON)
    arquivo: Mapped[str | None] = mapped_column(String(300))
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Activity(Base):
    __tablename__ = "activities"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    feito_em: Mapped[datetime] = mapped_column(DateTime, index=True)
    tipo: Mapped[str] = mapped_column(String(40))
    descricao: Mapped[str] = mapped_column(String(200))
    duracao_min: Mapped[float] = mapped_column(Float)
    intensidade: Mapped[str] = mapped_column(String(10))
    met: Mapped[float] = mapped_column(Float)
    peso_usado_kg: Mapped[float] = mapped_column(Float)
    kcal: Mapped[float] = mapped_column(Float)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    nome: Mapped[str] = mapped_column(String(60))
    tipo: Mapped[str] = mapped_column(String(10))  # gasto | receita
    arquivada: Mapped[bool] = mapped_column(default=False)


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    ocorrido_em: Mapped[datetime] = mapped_column(DateTime, index=True)
    valor_centavos: Mapped[int] = mapped_column(Integer)
    direcao: Mapped[str] = mapped_column(String(10))  # saida | entrada
    descricao: Mapped[str] = mapped_column(String(200))
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    forma_pagamento: Mapped[str | None] = mapped_column(String(20))
    origem: Mapped[str] = mapped_column(String(10), default="manual")  # manual | extrato
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)


class PendingImport(Base):
    """Lançamentos do extrato que faltam registrar, esperando o botão Importar."""
    __tablename__ = "pending_imports"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    dados: Mapped[dict] = mapped_column(JSON)
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class SummarySent(Base):
    """Resumos automáticos já enviados (evita repetir após reinício do servidor)."""
    __tablename__ = "summaries_sent"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    chave: Mapped[str] = mapped_column(String(30))  # ex.: semana:2026-11-29, mes:2026-11
    enviado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PendingQuestion(Base):
    """Mensagem parada esperando resposta do usuário. Nada é gravado enquanto existir."""
    __tablename__ = "pending_questions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    conversa: Mapped[str] = mapped_column(Text)  # mensagem original + perguntas e respostas
    telegram_msg_id: Mapped[int | None] = mapped_column(BigInteger)
    tipo_entrada: Mapped[str] = mapped_column(String(10), default="texto")
    criado_em: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
