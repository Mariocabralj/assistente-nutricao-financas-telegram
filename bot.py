"""Entrada do bot. Roda no PC por polling (não precisa de URL pública): python bot.py"""
import asyncio
import logging
import sys
from collections import deque

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.error import BadRequest, Conflict, NetworkError, TelegramError
from telegram.ext import (
    ApplicationBuilder, ApplicationHandlerStop, CallbackQueryHandler, CommandHandler, ContextTypes,
    MessageHandler, TypeHandler, filters,
)

import config
import core
import diet_reader
import food_lookup
import interpreter
import photo_reader
import statement_reader
import transcribe
from repo.db import get_or_create_user, make_session_factory
from services import diet, export, schedule, statement
from services import finance as fin
from services.tempo import now_local, to_utc_naive

# Logs nunca levam o texto das mensagens: só tipo de erro e ids.
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

PDF_MAX_MB = 15
VOZ_MAX_S = 300
_session_factory = None


def Session():
    """Conecta no banco só na primeira mensagem (importar o módulo, ex. nos testes, não conecta)."""
    global _session_factory
    if _session_factory is None:
        _session_factory = make_session_factory(config.DATABASE_URL)
    return _session_factory()


class RecentIds:
    """Lembra os últimos ids de atualização. O Telegram reenvia a mesma mensagem quando o
    servidor grátis demora para acordar; sem isso, ela seria processada (e cobrada) várias vezes."""

    def __init__(self, limite: int = 500):
        self.limite, self.fila, self.vistos = limite, deque(), set()

    def novo(self, update_id: int) -> bool:
        if update_id in self.vistos:
            return False
        self.fila.append(update_id)
        self.vistos.add(update_id)
        if len(self.fila) > self.limite:
            self.vistos.discard(self.fila.popleft())
        return True


def _run(telegram_id: int, nome: str | None, fn):
    """Abre uma sessão de banco, roda fn(session, user) e grava. Em erro, desfaz tudo."""
    with Session() as s:
        try:
            user = get_or_create_user(s, telegram_id, nome)
            out = fn(s, user)
            s.commit()
            return out
        except Exception:
            s.rollback()
            raise


def _chunks(texto: str, limite: int = 4000) -> list[str]:
    """O Telegram aceita até 4096 caracteres por mensagem: quebra nas linhas."""
    partes, atual = [], ""
    for linha in texto.split("\n"):
        if len(atual) + len(linha) + 1 > limite and atual:
            partes.append(atual)
            atual = ""
        atual += linha + "\n"
    return partes + [atual] if atual.strip() else partes


async def _send(update: Update, texto: str, markup=None) -> None:
    partes = _chunks(texto)
    for i, p in enumerate(partes):
        await update.effective_message.reply_text(p, reply_markup=markup if i == len(partes) - 1 else None)


async def gate(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if user is None or user.id not in config.ALLOWED_TELEGRAM_IDS:
        if update.effective_message:
            await update.effective_message.reply_text(
                f"Este bot é de uso restrito.\nSeu ID do Telegram é {user.id}" if user else "Este bot é de uso restrito.")
        log.info("acesso negado telegram_id=%s", user.id if user else None)
        raise ApplicationHandlerStop


async def _call(update: Update, fn):
    """Roda fn no banco fora do loop do Telegram e traduz erros em mensagens curtas."""
    u = update.effective_user
    try:
        return await asyncio.to_thread(_run, u.id, u.first_name, fn)
    except interpreter.InterpretacaoFalhou as e:
        log.warning("interpretacao falhou telegram_id=%s %s", u.id, e)
        return "Não consegui interpretar essa mensagem. Pode reformular?"
    except food_lookup.BuscaFalhou as e:
        log.warning("busca de alimento falhou telegram_id=%s %s", u.id, e)
        return "Não consegui pesquisar os valores desse alimento agora. Nada foi registrado. Tente de novo em instantes."
    except (diet_reader.LeituraFalhou, statement_reader.LeituraFalhou) as e:
        log.warning("leitura de pdf falhou telegram_id=%s %s", u.id, e)
        return "Não consegui ler esse PDF. Nada foi alterado."
    except Exception as e:
        log.error("erro telegram_id=%s tipo=%s", u.id, type(e).__name__)
        return f"Deu erro ({type(e).__name__}). Nada foi registrado."


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    await msg.chat.send_action("typing")
    await _send(update, await _call(update, lambda s, user: core.handle_text(
        s, user, msg.text, now_local(), interpreter.interpret, food_lookup.lookup, msg_id=msg.message_id)))


async def _diet_flow(update: Update, arquivo: bytes, media_type: str, nome: str | None) -> None:
    await update.effective_message.reply_text("Lendo a dieta, leva uns 30 segundos...")
    await update.effective_message.chat.send_action("typing")

    def ler(s, user):
        d = diet_reader.read_diet(arquivo, media_type)
        if not d.e_dieta or not d.refeicoes:
            return "Isso não parece um plano alimentar. Nada foi alterado.", None
        p = diet.save_pending(s, user, d, nome)
        botoes = InlineKeyboardMarkup([[
            InlineKeyboardButton("Confirmar", callback_data=f"dieta_ok:{p.id}"),
            InlineKeyboardButton("Cancelar", callback_data=f"dieta_cancela:{p.id}"),
        ]])
        return diet.format_extracted(d), botoes

    out = await _call(update, ler)
    texto, botoes = out if isinstance(out, tuple) else (out, None)
    await _send(update, texto, botoes)


async def on_pdf(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    doc = update.effective_message.document
    if doc.file_size and doc.file_size > PDF_MAX_MB * 1024 * 1024:
        await _send(update, f"PDF grande demais (limite {PDF_MAX_MB} MB).")
        return
    pdf = bytes(await (await doc.get_file()).download_as_bytearray())
    try:
        tipo = await asyncio.to_thread(statement_reader.classify_pdf, pdf)
    except Exception as e:
        log.warning("classificacao de pdf falhou tipo=%s", type(e).__name__)
        tipo = "dieta"  # o leitor de dieta ainda confere se é plano alimentar
    if tipo == "extrato":
        await _statement_flow(update, pdf)
    elif tipo == "dieta":
        await _diet_flow(update, pdf, "application/pdf", doc.file_name)
    else:
        await _send(update, "Esse PDF não parece dieta nem extrato bancário. Nada foi alterado.")


async def _statement_flow(update: Update, pdf: bytes) -> None:
    await update.effective_message.reply_text("Lendo o extrato e conferindo com seus registros, leva até 1 minuto...")
    await update.effective_message.chat.send_action("typing")

    def conferir(s, user):
        nomes = [c.nome for c in fin.categories(s, user.id)]
        ext = statement_reader.read_statement(pdf, nomes)
        lancs = [l.model_dump() for l in ext.lancamentos]
        r = statement.reconcile(s, user, lancs)
        texto = statement.format_report(r, sum(1 for l in lancs if l["ignorar"]))
        if not r["faltando"]:
            return texto, None
        p = statement.save_pending(s, user, r["faltando"])
        botoes = InlineKeyboardMarkup([[
            InlineKeyboardButton(f"Importar os {len(r['faltando'])} faltantes", callback_data=f"extrato_ok:{p.id}"),
            InlineKeyboardButton("Não importar", callback_data=f"extrato_cancela:{p.id}"),
        ]])
        return texto, botoes

    out = await _call(update, conferir)
    texto, botoes = out if isinstance(out, tuple) else (out, None)
    await _send(update, texto, botoes)


async def on_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    voz = msg.voice or msg.audio
    if voz.duration and voz.duration > VOZ_MAX_S:
        await _send(update, f"Áudio longo demais (limite {VOZ_MAX_S // 60} minutos).")
        return
    await msg.chat.send_action("typing")
    audio = bytes(await (await voz.get_file()).download_as_bytearray())
    try:
        texto = await asyncio.to_thread(transcribe.transcribe, audio)
    except transcribe.TranscricaoFalhou as e:
        log.warning("transcricao falhou telegram_id=%s %s", update.effective_user.id, e)
        await _send(update, "Não consegui entender o áudio. Pode mandar de novo ou escrever?")
        return
    resposta = await _call(update, lambda s, user: core.handle_text(
        s, user, texto, now_local(), interpreter.interpret, food_lookup.lookup,
        msg_id=msg.message_id, tipo_entrada="voz"))
    await _send(update, f"Ouvi: \"{texto}\"\n\n{resposta}")


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.effective_message
    if msg.photo:
        arquivo, media_type = msg.photo[-1], "image/jpeg"  # a maior resolução
    else:
        arquivo, media_type = msg.document, msg.document.mime_type
    if media_type not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
        await _send(update, "Formato de imagem não suportado. Mande como foto normal.")
        return
    await msg.chat.send_action("typing")
    imagem = bytes(await (await arquivo.get_file()).download_as_bytearray())
    try:
        leitura = await asyncio.to_thread(photo_reader.read_photo, imagem, msg.caption, media_type)
    except Exception as e:
        log.warning("foto falhou telegram_id=%s tipo=%s", update.effective_user.id, type(e).__name__)
        await _send(update, "Não consegui ler essa foto. Pode descrever o que comeu?")
        return
    if leitura.tipo == "dieta":
        await _diet_flow(update, imagem, media_type, "foto da dieta")
    elif leitura.tipo == "outro":
        await _send(update, "Não identifiquei comida, rótulo ou dieta nessa foto.")
    else:
        await _send(update, await _call(update, lambda s, user: core.start_from_photo(
            s, user, leitura.tipo, leitura.descricao, leitura.pergunta, msg.caption, msg.message_id)))


async def on_diet_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    try:
        await q.answer()
    except BadRequest:  # botão antigo: o Telegram já expirou o "carregando" do clique
        pass
    acao, pid = q.data.split(":")
    fn = {"dieta_ok": diet.confirm, "dieta_cancela": diet.cancel,
          "extrato_ok": statement.import_missing, "extrato_cancela": statement.cancel_import}[acao]
    texto = await _call(update, lambda s, user: fn(s, user, int(pid)))
    await _send(update, texto)  # a resposta vem primeiro: nada abaixo pode impedi-la
    try:
        await q.edit_message_reply_markup(None)  # tira os botões para não confirmar duas vezes
    except BadRequest as e:  # ex.: botões já removidos (clique duplo)
        log.info("botoes nao removidos: %s", e.message)


async def cmd_hoje(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, await _call(update, lambda s, user: (core.ensure_diet(s, user), core.day_summary(s, user, now_local()))[1]))


async def cmd_semana(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, await _call(update, lambda s, user: core.week_summary(s, user, now_local())))


async def cmd_mes(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, await _call(update, lambda s, user: core.month_summary(s, user, now_local())))


async def cmd_categorias(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, await _call(update, lambda s, user: fin.list_categories(s, user.id)))


async def cmd_exportar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    arquivos = await _call(update, export.export_all)
    if isinstance(arquivos, str):  # mensagem de erro
        await _send(update, arquivos)
        return
    for nome, dados in arquivos.items():
        await update.effective_message.reply_document(InputFile(dados, filename=nome))


async def job_manter_acordado(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Render grátis dorme após 15 min sem acesso. Chamar o próprio endereço público conta como acesso."""
    import httpx
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(f"{config.WEBHOOK_URL}/saude")
        log.info("auto-ping %s", r.status_code)
    except httpx.HTTPError as e:
        log.warning("auto-ping falhou: %s", type(e).__name__)


async def job_resumos(context: ContextTypes.DEFAULT_TYPE) -> None:
    """A cada 30 min: envia resumos devidos (domingo 21h e dia 1 às 8h) que ainda não saíram."""
    for telegram_id in config.ALLOWED_TELEGRAM_IDS:
        def pendentes(s, user):
            return schedule.due(s, user, now_local())
        try:
            devidos = await asyncio.to_thread(_run, telegram_id, None, pendentes)
            for chave, texto in devidos:
                for parte in _chunks(texto):
                    await context.bot.send_message(telegram_id, parte)
                await asyncio.to_thread(_run, telegram_id, None, lambda s, user, c=chave: schedule.mark_sent(s, user, c))
                log.info("resumo enviado telegram_id=%s chave=%s", telegram_id, chave)
        except Exception as e:
            log.error("resumo falhou telegram_id=%s tipo=%s", telegram_id, type(e).__name__)


async def cmd_dieta(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, await _call(update, diet.format_current))


async def cmd_peso(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.args:
        try:
            kg = float(context.args[0].replace(",", "."))
        except ValueError:
            await _send(update, "Use assim: /peso 92,4")
            return
        if not 30 <= kg <= 300:
            await _send(update, "Esse peso parece errado. Use assim: /peso 92,4")
            return
        await _send(update, await _call(update, lambda s, user: diet.register_weight(s, user, kg, to_utc_naive(now_local()))))
    else:
        await _send(update, await _call(update, diet.weight_history))


async def cmd_desfazer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, await _call(update, core.undo))


async def cmd_ajuda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _send(update, core.AJUDA)


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    e = context.error
    if isinstance(e, Conflict):
        log.error("outro bot.py já está rodando com este token. Feche as outras janelas do bot.")
        return
    if isinstance(e, BadRequest):
        # A descrição vem do Telegram (ex.: "Message is too long"), não contém o texto do usuário.
        log.error("Telegram recusou a resposta: %s", e.message)
    elif isinstance(e, NetworkError):
        log.warning("sem conexão com o Telegram, tentando de novo (%s)", type(e).__name__)
        return
    else:
        log.error("erro não tratado: %s", type(e).__name__)
    if isinstance(update, Update) and update.effective_chat:
        try:
            await context.bot.send_message(update.effective_chat.id, "Deu um erro ao te responder. Tente de novo; se repetir, me avise.")
        except TelegramError:
            pass


async def run_webhook(app) -> None:
    """Servidor (Render): o Telegram entrega as mensagens em POST /telegram; GET /saude responde 'ok' para o ping."""
    import secrets

    import uvicorn
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse, Response
    from starlette.routing import Route

    segredo = secrets.token_urlsafe(32)  # o Telegram manda de volta em cada entrega; barra requisições falsas
    vistos = RecentIds()

    async def telegram(request: Request) -> Response:
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != segredo:
            return Response(status_code=403)
        dados = await request.json()
        uid = dados.get("update_id")
        if not vistos.novo(uid):
            log.info("atualizacao repetida ignorada id=%s", uid)
            return Response()
        log.info("atualizacao recebida id=%s", uid)
        await app.update_queue.put(Update.de_json(dados, app.bot))
        return Response()

    async def saude(_: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    web = Starlette(routes=[Route("/telegram", telegram, methods=["POST"]), Route("/saude", saude, methods=["GET", "HEAD"])])
    server = uvicorn.Server(uvicorn.Config(web, host="0.0.0.0", port=config.PORT, log_level="warning"))
    async with app:
        await app.bot.set_webhook(f"{config.WEBHOOK_URL}/telegram", secret_token=segredo, drop_pending_updates=False)
        await app.start()
        log.info("bot rodando por webhook na porta %s", config.PORT)
        await server.serve()
        await app.stop()


def main() -> None:
    faltando = [n for n, v in (("TELEGRAM_BOT_TOKEN", config.TELEGRAM_BOT_TOKEN),
                               ("ANTHROPIC_API_KEY", config.ANTHROPIC_API_KEY)) if not v]
    if faltando:
        sys.exit(f"Faltam variáveis no .env: {', '.join(faltando)}. Veja o README.")
    if not config.ALLOWED_TELEGRAM_IDS:
        log.warning("ALLOWED_TELEGRAM_IDS vazio: ninguém é atendido. Mande uma mensagem ao bot para ver seu ID.")

    builder = ApplicationBuilder().token(config.TELEGRAM_BOT_TOKEN)
    if config.WEBHOOK_URL:
        builder = builder.updater(None)  # no servidor quem recebe as mensagens é o run_webhook
    app = builder.build()
    app.add_handler(TypeHandler(Update, gate), group=-1)
    app.add_handler(CommandHandler(["start", "ajuda"], cmd_ajuda))
    app.add_handler(CommandHandler("hoje", cmd_hoje))
    app.add_handler(CommandHandler("semana", cmd_semana))
    app.add_handler(CommandHandler("mes", cmd_mes))
    app.add_handler(CommandHandler("categorias", cmd_categorias))
    app.add_handler(CommandHandler("exportar", cmd_exportar))
    app.job_queue.run_repeating(job_resumos, interval=1800, first=60)
    if config.WEBHOOK_URL:
        app.job_queue.run_repeating(job_manter_acordado, interval=600, first=120)
    app.add_handler(CommandHandler("dieta", cmd_dieta))
    app.add_handler(CommandHandler("peso", cmd_peso))
    app.add_handler(CommandHandler("desfazer", cmd_desfazer))
    app.add_handler(CallbackQueryHandler(on_diet_button, pattern=r"^(dieta|extrato)_(ok|cancela):\d+$"))
    app.add_handler(MessageHandler(filters.Document.PDF, on_pdf))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, on_voice))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    if config.WEBHOOK_URL:
        asyncio.run(run_webhook(app))
    else:
        log.info("bot rodando no PC (Ctrl+C para parar)")
        app.run_polling()


if __name__ == "__main__":
    main()
