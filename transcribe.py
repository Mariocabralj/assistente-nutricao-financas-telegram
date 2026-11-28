"""Transcreve mensagens de voz do Telegram (OGG/Opus) com a OpenAI. Não precisa de ffmpeg."""
import openai

import config

# Ajuda o modelo com palavras que ele erraria (marcas, termos da dieta).
DICA = "Diário alimentar e de gastos em português do Brasil. Ex.: McDonald's, iFood, tapioca, cuscuz, macaxeira, whey, jiu-jitsu."


class TranscricaoFalhou(Exception):
    pass


def transcribe(audio: bytes) -> str:
    if not config.OPENAI_API_KEY:
        raise TranscricaoFalhou("OPENAI_API_KEY vazio")
    client = openai.OpenAI(api_key=config.OPENAI_API_KEY)
    try:
        r = client.audio.transcriptions.create(
            model=config.MODEL_TRANSCRIBE, file=("voz.ogg", audio, "audio/ogg"), language="pt", prompt=DICA,
        )
    except openai.OpenAIError as e:
        raise TranscricaoFalhou(type(e).__name__) from e
    texto = (r.text or "").strip()
    if not texto:
        raise TranscricaoFalhou("transcrição vazia")
    return texto
