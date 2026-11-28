from datetime import date, datetime, timedelta

import config
from repo.models import Event, FoodCacheHistory, FoodItem
from services import nutrition as nut
from services.tempo import day_bounds_utc, resolve_when, to_utc_naive


# ---------- tempo (fuso padrão, UTC-3) ----------

def test_dia_local_em_utc():
    inicio, fim = day_bounds_utc(date(2026, 11, 29))
    assert inicio == datetime(2026, 11, 29, 3, 0)
    assert fim == datetime(2026, 11, 30, 3, 0)


def test_23h30_de_domingo_conta_no_domingo():
    domingo_2330 = to_utc_naive(datetime(2026, 11, 29, 23, 30, tzinfo=config.TZ))
    inicio, fim = day_bounds_utc(date(2026, 11, 29))
    assert inicio <= domingo_2330 < fim  # em UTC já é segunda 02:30, mas é domingo no fuso local


def test_resolve_when(agora):
    assert resolve_when(agora) == agora
    ontem_noite = resolve_when(agora, dias_atras=1, periodo="noite")
    assert (ontem_noite.day, ontem_noite.hour) == (27, 20)
    assert resolve_when(agora, hora="09:15").hour == 9
    # "jantei" às 13h: o jantar padrão (20h) estaria no futuro, então usa agora
    assert resolve_when(agora, periodo="jantar") == agora


def test_url_do_supabase_vira_pg8000():
    from repo.db import normalize_url
    assert normalize_url("postgresql://u:p@h:5432/postgres") == "postgresql+pg8000://u:p@h:5432/postgres"
    assert normalize_url("sqlite:///dados.db") == "sqlite:///dados.db"


def test_texto_longo_e_cortado_no_tamanho_da_coluna(s, user):
    c = nut.save_cache(s, user.id, "x", None, "u", nut.Fatos(1, 1, 1, 1, None, "f" * 999, "http://" + "a" * 999, "alta"), "t")
    assert len(c.fonte) == 300 and len(c.fonte_url) == 500


# ---------- nutrição ----------

def test_normalizacao_da_chave():
    assert nut.cache_key("Pão de Açúcar ", "McDonald's", "Fatia") == "pao de acucar|mcdonalds|fatia"


def test_multiplica_pela_quantidade():
    f = nut.Fatos(280, 12, 30, 12, 110, "x", None, "alta")
    item = nut.build_food_item(1, 1, datetime(2026, 1, 1), None, "pizza", None, 3, "fatia", f)
    assert (item.kcal, item.proteina_g, item.carbo_g, item.gordura_g, item.gramas) == (840, 36, 90, 36, 330)


def test_cache_evita_segunda_busca(s, user, lookup):
    nut.get_facts(s, user.id, "pizza", None, "fatia", lookup)
    f, do_cache = nut.get_facts(s, user.id, "Pizza", None, "fatias".rstrip("s"), lookup)
    assert do_cache and f.kcal == 280
    assert len(lookup.chamadas) == 1


def test_estimativa_fraca_e_velha_e_pesquisada_de_novo(s, user, lookup):
    c = nut.save_cache(s, user.id, "pizza", None, "fatia", nut.Fatos(999, 1, 1, 1, None, "estimativa", None, "baixa"), "t")
    c.atualizado_em -= timedelta(days=31)
    f, do_cache = nut.get_facts(s, user.id, "pizza", None, "fatia", lookup)
    assert not do_cache and f.kcal == 280


def test_kcal_informado_pelo_usuario_atualiza_cache_e_guarda_historico(s, user, lookup):
    nut.get_facts(s, user.id, "pizza", None, "fatia", lookup)
    f = nut.apply_user_kcal(s, user.id, "pizza", None, "fatia", 140, lookup)
    assert f.kcal == 140 and f.proteina_g == 6  # macros reescalados pela metade
    assert f.fonte == "informado pelo usuário"
    hist = s.query(FoodCacheHistory).all()
    assert len(hist) == 1 and hist[0].valores["kcal"] == 280


def test_total_do_dia_ignora_apagados_e_outros_dias(s, user):
    ev = Event(user_id=user.id, texto_original="x")
    s.add(ev)
    s.flush()
    f = nut.Fatos(100, 10, 10, 1, None, "x", None, "alta")
    hoje = to_utc_naive(datetime(2026, 11, 28, 12, 0, tzinfo=config.TZ))
    ontem = to_utc_naive(datetime(2026, 11, 27, 23, 59, tzinfo=config.TZ))
    vivos = [nut.build_food_item(user.id, ev.id, hoje, None, "a", None, 2, "u", f),
             nut.build_food_item(user.id, ev.id, hoje, None, "b", None, 1, "u", f)]
    apagado = nut.build_food_item(user.id, ev.id, hoje, None, "c", None, 5, "u", f)
    apagado.deleted_at = hoje
    outro_dia = nut.build_food_item(user.id, ev.id, ontem, None, "d", None, 5, "u", f)
    s.add_all([*vivos, apagado, outro_dia])
    s.flush()
    t = nut.day_totals(s, user.id, *day_bounds_utc(date(2026, 11, 28)))
    assert (t.kcal, t.proteina_g) == (300, 30)


def test_texto_do_dia_mostra_quanto_passou(s, user):
    from repo.db import current_diet
    meta = current_diet(s, user.id, datetime(2026, 11, 28))
    txt = nut.format_day(nut.Totais(2350.4, 160, 250, 70), date(2026, 11, 28), date(2026, 11, 28), meta)
    assert txt.startswith("Hoje: 2.350 de 2.000 kcal (passou 350)")
    assert "P 160/150g" in txt
    txt2 = nut.format_day(nut.Totais(1500, 0, 0, 0), date(2026, 11, 27), date(2026, 11, 28), meta)
    assert txt2.startswith("Dia 27/11: 1.500 de 2.000 kcal (faltam 500)")


def test_formato_numeros_brasileiro():
    assert nut.n(12345.6) == "12.346"
    assert nut.qtd(2.0) == "2" and nut.qtd(1.5) == "1,5"


def test_item_formatado():
    item = FoodItem(nome="queijo quente", marca="McDonald's", quantidade=2, unidade="unidade",
                    kcal=600, proteina_g=28, carbo_g=60, gordura_g=26, fonte="mcdonalds.com.br", confianca="alta")
    assert nut.format_item(item) == ("• 2× queijo quente (McDonald's): 600 kcal | "
                                     "P 28g C 60g G 26g · mcdonalds.com.br")


def test_plural_das_medidas():
    assert nut.describe_quantity(3, "fatia", "pizza") == "3 fatias de pizza"
    assert nut.describe_quantity(2, "colher de sopa", "arroz") == "2 colheres de sopa de arroz"
    assert nut.describe_quantity(1, "porção pequena", "batata frita") == "1 porção pequena de batata frita"
    assert nut.describe_quantity(2, "porção pequena", "batata frita") == "2 porções pequenas de batata frita"
    assert nut.describe_quantity(200, "g", "frango") == "200 g de frango"
