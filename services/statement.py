"""Confere o extrato com o que foi registrado: mesmo sentido, mesmo valor, data com até 1 dia de diferença."""
from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import Session

from config import TZ
from repo.models import Event, PendingImport, User
from services import finance as fin
from services.nutrition import normalize
from services.tempo import range_utc, to_local, to_utc_naive

TOLERANCIA_DIAS = 1


def _palavras(txt: str) -> set[str]:
    return {p for p in normalize(txt).split() if len(p) >= 4}


def reconcile(s: Session, user: User, lancamentos: list[dict]) -> dict:
    """lancamentos: dicts com data (AAAA-MM-DD), descricao, valor, tipo, categoria, ignorar."""
    validos = [l for l in lancamentos if not l["ignorar"]]
    if not validos:
        return {"inicio": None, "fim": None, "faltando": [], "sobrando": [], "diferentes": [], "conferidos": 0}
    datas = [date.fromisoformat(l["data"]) for l in validos]
    inicio, fim = min(datas), max(datas)
    ini_utc, fim_utc = range_utc(inicio - timedelta(days=TOLERANCIA_DIAS), fim + timedelta(days=1 + TOLERANCIA_DIAS))
    registrados = fin.transactions(s, user.id, ini_utc, fim_utc)
    livres = list(registrados)
    sobra_extrato, conferidos = [], 0

    for l in sorted(validos, key=lambda x: x["data"]):
        d, cent = date.fromisoformat(l["data"]), fin.to_cents(l["valor"])
        direcao = "saida" if l["tipo"] == "gasto" else "entrada"
        par = next((t for t in livres if t.direcao == direcao and t.valor_centavos == cent
                    and abs((to_local(t.ocorrido_em).date() - d).days) <= TOLERANCIA_DIAS), None)
        if par:
            livres.remove(par)
            conferidos += 1
        else:
            sobra_extrato.append(l)

    diferentes, faltando = [], []
    for l in sobra_extrato:
        d = date.fromisoformat(l["data"])
        direcao = "saida" if l["tipo"] == "gasto" else "entrada"
        par = next((t for t in livres if t.direcao == direcao and abs((to_local(t.ocorrido_em).date() - d).days) <= TOLERANCIA_DIAS
                    and _palavras(t.descricao) & _palavras(l["descricao"])), None)
        if par:
            livres.remove(par)
            diferentes.append((l, par))
        else:
            faltando.append(l)
    sobrando = [t for t in livres if inicio <= to_local(t.ocorrido_em).date() <= fim]
    return {"inicio": inicio, "fim": fim, "faltando": faltando, "sobrando": sobrando, "diferentes": diferentes,
            "conferidos": conferidos}


def format_report(r: dict, ignorados: int) -> str:
    if r["inicio"] is None:
        return "Não encontrei lançamentos para conferir nesse extrato."
    linhas = [f"Extrato de {r['inicio']:%d/%m} a {r['fim']:%d/%m}: {r['conferidos']} lançamento(s) batem com o que você registrou."]
    if ignorados:
        linhas.append(f"Ignorei {ignorados} (pagamento de fatura, transferência entre suas contas, investimentos).")
    if r["faltando"]:
        total = sum(fin.to_cents(l["valor"]) for l in r["faltando"] if l["tipo"] == "gasto")
        linhas += ["", f"No extrato e NÃO registrados ({len(r['faltando'])}, gastos somam {fin.brl(total)}):"]
        linhas += [f"• {date.fromisoformat(l['data']):%d/%m} {l['descricao']}: {fin.brl(fin.to_cents(l['valor']))} ({l['categoria']})"
                   + ("" if l["tipo"] == "gasto" else " [receita]") for l in r["faltando"]]
    if r["diferentes"]:
        linhas += ["", "Valores diferentes:"]
        linhas += [f"• {date.fromisoformat(l['data']):%d/%m} {l['descricao']}: extrato {fin.brl(fin.to_cents(l['valor']))}, "
                   f"registrado {fin.brl(t.valor_centavos)}" for l, t in r["diferentes"]]
    if r["sobrando"]:
        linhas += ["", "Registrados e NÃO estão no extrato (dinheiro, outro cartão ou engano):"]
        linhas += [f"• {to_local(t.ocorrido_em):%d/%m} {t.descricao}: {fin.brl(t.valor_centavos)}" for t in r["sobrando"]]
    if not (r["faltando"] or r["diferentes"] or r["sobrando"]):
        linhas.append("Tudo conferido, nada faltando.")
    return "\n".join(linhas)


def save_pending(s: Session, user: User, faltando: list[dict]) -> PendingImport:
    for p in s.query(PendingImport).filter_by(user_id=user.id):
        s.delete(p)
    p = PendingImport(user_id=user.id, dados={"lancamentos": faltando})
    s.add(p)
    s.flush()
    return p


def import_missing(s: Session, user: User, pending_id: int) -> str:
    p = s.get(PendingImport, pending_id)
    if p is None or p.user_id != user.id:
        return "Essa conferência expirou. Mande o extrato de novo."
    lancs = p.dados["lancamentos"]
    ev = Event(user_id=user.id, texto_original=f"[Importação de extrato: {len(lancs)} lançamentos]", tipo_entrada="extrato")
    s.add(ev)
    s.flush()
    for l in lancs:
        quando = to_utc_naive(datetime.combine(date.fromisoformat(l["data"]), time(12, 0), TZ))
        s.add(fin.build(s, user.id, ev.id, quando, l["tipo"], l["valor"], l["descricao"], l["categoria"], None, origem="extrato"))
    s.delete(p)
    s.flush()
    return f"Importei {len(lancs)} lançamento(s) do extrato. Se quiser voltar atrás, mande /desfazer."


def cancel_import(s: Session, user: User, pending_id: int) -> str:
    p = s.get(PendingImport, pending_id)
    if p is not None and p.user_id == user.id:
        s.delete(p)
    return "Ok, não importei nada."
