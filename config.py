"""Lê as configurações do arquivo .env. Nenhuma chave fica no código."""
import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

# Fuso de todos os cálculos de "hoje", semana e mês. Ex.: America/Sao_Paulo, America/Manaus, America/Fortaleza.
TIMEZONE = os.getenv("TIMEZONE", "America/Sao_Paulo")
TZ = ZoneInfo(TIMEZONE)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///dados.db")

ALLOWED_TELEGRAM_IDS = {
    int(x) for x in os.getenv("ALLOWED_TELEGRAM_IDS", "").replace(" ", "").split(",") if x
}

MODEL_INTERPRETER = os.getenv("MODEL_INTERPRETER", "claude-haiku-5-5")
MODEL_LOOKUP = os.getenv("MODEL_LOOKUP", "claude-sonnet-5-5")

# Servidor (Render): com WEBHOOK_URL o bot recebe por webhook; sem, usa polling (PC).
# O Render preenche RENDER_EXTERNAL_URL e PORT sozinho.
WEBHOOK_URL = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL", "")
PORT = int(os.getenv("PORT", "10000"))

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
MODEL_TRANSCRIBE = os.getenv("MODEL_TRANSCRIBE", "gpt-4o-mini-transcribe")


def _float(name: str) -> float | None:
    v = os.getenv(name, "").strip().replace(",", ".")
    return float(v) if v else None


# Meta provisória da fase 1 (vem da dieta do nutricionista). Na fase 3 a dieta entra pelo bot.
META_KCAL = _float("META_KCAL")
META_PROTEINA_G = _float("META_PROTEINA_G")
META_CARBO_G = _float("META_CARBO_G")
META_GORDURA_G = _float("META_GORDURA_G")
