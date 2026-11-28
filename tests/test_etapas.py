"""Extrato, resumos automáticos, resumo do mês e exportação (sem API)."""
from datetime import date, datetime, time, timedelta

import config
from repo.models import Event, SummarySent, Transaction
from services import export, finance as fin, reports, schedule, statement
from services.tempo import to_utc_naive


def lanc(s, user, dia, valor, desc, cat="Outros", tipo="gasto"):
    ev = Event(user_id=user.id, texto_original="x")
    s.add(ev)
    s.flush()
    t = fin.build(s, user.id, ev.id, to_utc_naive(datetime.combine(dia, time(12), config.TZ)), tipo, valor, desc, cat, None)
    s.add(t)
    s.flush()
    return t


def L(d, valor, desc, tipo="gasto", cat="Delivery", ignorar=False):
    return {"data": d, "descricao": desc, "valor": valor, "tipo": tipo, "categoria": cat, "ignorar": ignorar}


def test_conferencia_do_extrato(s, user):
    lanc(s, user, date(2026, 11, 10), 37, "iFood pizza")        # bate (data 1 dia depois no extrato)
    lanc(s, user, date(2026, 11, 12), 120, "Mercado Extra")     # valor diferente
    lanc(s, user, date(2026, 11, 13), 30, "Feira")              # só registrado (dinheiro)
    lanc(s, user, date(2026, 11, 25), 80, "Farmácia")           # fora do período do extrato: não entra
    extrato = [L("2026-11-11", 37.0, "IFD*IFOOD"), L("2026-11-12", 125.9, "Extra Mercado", cat="Mercado"),
               L("2026-11-14", 59.9, "Netflix", cat="Assinaturas"), L("2026-11-20", 2000, "Pagamento fatura", ignorar=True)]
    r = statement.reconcile(s, user, extrato)
    assert r["conferidos"] == 1
    assert [l["descricao"] for l in r["faltando"]] == ["Netflix"]
    assert len(r["diferentes"]) == 1 and r["diferentes"][0][1].descricao == "Mercado Extra"
    assert [t.descricao for t in r["sobrando"]] == ["Feira"]
    txt = statement.format_report(r, 1)
    assert "1 lançamento(s) batem" in txt and "Ignorei 1" in txt
    assert "• 14/11 Netflix: R$ 59,90 (Assinaturas)" in txt
    assert "extrato R$ 125,90, registrado R$ 120,00" in txt


def test_importar_faltantes_e_desfazer(s, user):
    p = statement.save_pending(s, user, [L("2026-11-14", 59.9, "Netflix", cat="Assinaturas")])
    assert statement.import_missing(s, user, p.id).startswith("Importei 1")
    t = s.query(Transaction).one()
    assert (t.valor_centavos, t.origem) == (5990, "extrato")
    assert "expirou" in statement.import_missing(s, user, p.id)  # não importa duas vezes
    import core
    assert core.undo(s, user) == "Desfeito: Netflix R$ 59,90."


def test_resumo_semanal_sai_domingo_21h_uma_vez(s, user):
    user.criado_em = datetime(2026, 11, 25)
    sab = datetime(2026, 11, 28, 22, 0, tzinfo=config.TZ)
    assert [c for c, _ in schedule.due(s, user, sab)] == []           # domingo 22/11 foi antes do cadastro
    dom_20h = datetime(2026, 11, 29, 20, 0, tzinfo=config.TZ)
    dom_21h = datetime(2026, 11, 29, 21, 5, tzinfo=config.TZ)
    assert [c for c, _ in schedule.due(s, user, dom_20h)] == []
    devidos = schedule.due(s, user, dom_21h)
    assert [c for c, _ in devidos] == ["semana:2026-11-29"]
    assert devidos[0][1].startswith("Resumo da semana")
    schedule.mark_sent(s, user, "semana:2026-11-29")
    assert schedule.due(s, user, dom_21h + timedelta(hours=3)) == []  # reinício do servidor não repete


def test_resumo_mensal_dia_1_as_8h(s, user):
    user.criado_em = datetime(2026, 11, 20)
    lanc(s, user, date(2026, 11, 10), 50, "iFood", "Delivery")
    antes = datetime(2026, 12, 1, 7, 0, tzinfo=config.TZ)
    depois = datetime(2026, 12, 1, 8, 30, tzinfo=config.TZ)
    assert all(not c.startswith("mes:") for c, _ in schedule.due(s, user, antes))
    mensal = [x for x in schedule.due(s, user, depois) if x[0].startswith("mes:")]
    assert mensal[0][0] == "mes:2026-11" and "Delivery: R$ 50,00" in mensal[0][1]


def test_resumo_do_mes_compara_e_acha_recorrentes(s, user):
    lanc(s, user, date(2026, 10, 5), 39.9, "Netflix", "Assinaturas")
    lanc(s, user, date(2026, 10, 9), 100, "iFood", "Delivery")
    lanc(s, user, date(2026, 11, 5), 39.9, "Netflix", "Assinaturas")
    lanc(s, user, date(2026, 11, 9), 250, "iFood", "Delivery")
    lanc(s, user, date(2026, 11, 1), 5000, "Salário", "Salário", tipo="receita")
    txt = reports.finance_month(s, user, date(2026, 11, 1))
    assert "Gastos: R$ 289,90 (outubro: R$ 139,90, +107%)" in txt
    assert "Receitas: R$ 5.000,00 · Saldo: R$ 4.710,10" in txt
    assert "Onde mais aumentou: Delivery (+R$ 150,00)" in txt
    assert "Gastos recorrentes:" in txt and "Netflix" in txt


def test_exportar_csv(s, user):
    lanc(s, user, date(2026, 11, 9), 25.5, "Uber", "Transporte")
    arquivos = export.export_all(s, user)
    assert set(arquivos) == {"refeicoes.csv", "atividades.csv", "financas.csv", "peso.csv"}
    texto = arquivos["financas.csv"].decode("utf-8-sig")
    assert "09/11/2026 12:00;gasto;25,50;Transporte;Uber;;manual" in texto


def test_brl():
    assert fin.brl(123456) == "R$ 1.234,56" and fin.brl(5) == "R$ 0,05"
