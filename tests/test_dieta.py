"""Dieta e peso, sem chamar a API (a leitura do PDF é simulada)."""
from datetime import datetime, timedelta

import config
import core
from diet_reader import DietaExtraida, RefeicaoDieta
from repo.db import current_diet
from repo.models import DietMeal, PendingDiet, utcnow
from services import diet
from test_fluxo import I, Roteiro


def dieta(meta=None, **kw):
    return DietaExtraida(
        e_dieta=True, meta_kcal_informada=meta, proteina_g=kw.get("p"), carbo_g=None, gordura_g=None,
        refeicoes=[
            RefeicaoDieta(tipo="cafe_da_manha", nome="Café da manhã", horario="7h", itens="2 ovos\n1 pão integral", kcal_estimado=350),
            RefeicaoDieta(tipo="almoco", nome="Almoço", horario="12h", itens="4 col. arroz\n120 g frango", kcal_estimado=600),
            RefeicaoDieta(tipo="jantar", nome="Jantar", horario="19h", itens="Opção 1: omelete / Opção 2: sopa", kcal_estimado=450),
        ],
        observacoes="2 L de água por dia", peso_kg_no_documento=95.0,
    )


def test_meta_escrita_no_pdf_vence_a_soma():
    assert diet.meta_from(dieta(meta=1800)) == (1800, "informada")


def test_sem_meta_escrita_soma_as_refeicoes_e_avisa():
    assert diet.meta_from(dieta()) == (1400, "estimada")
    assert "somei uma opção de cada refeição, é aproximada" in diet.format_extracted(dieta())


def test_nada_muda_antes_de_confirmar(s, user):
    antes = current_diet(s, user.id, utcnow()).kcal_meta
    diet.save_pending(s, user, dieta(meta=1800, p=140), "dieta.pdf")
    assert current_diet(s, user.id, utcnow()).kcal_meta == antes


def test_confirmar_cria_nova_versao_e_guarda_a_anterior(s, user):
    p = diet.save_pending(s, user, dieta(meta=1800, p=140), "dieta.pdf")
    assert diet.confirm(s, user, p.id).startswith("Dieta cadastrada. Meta: 1.800 kcal/dia")
    v = current_diet(s, user.id, utcnow() + timedelta(seconds=1))
    assert (v.kcal_meta, v.proteina_g, v.meta_origem, v.arquivo_origem) == (1800, 140, "informada", "dieta.pdf")
    assert s.query(DietMeal).filter_by(diet_version_id=v.id).count() == 3
    assert current_diet(s, user.id, datetime(2026, 1, 1)).kcal_meta == 2000  # a antiga continua no histórico
    assert s.query(PendingDiet).count() == 0
    assert user.peso_atual_kg == 95.0


def test_cancelar_nao_altera(s, user):
    p = diet.save_pending(s, user, dieta(meta=1800), "dieta.pdf")
    diet.cancel(s, user, p.id)
    assert current_diet(s, user.id, utcnow()).kcal_meta == 2000
    assert "expirou" in diet.confirm(s, user, p.id)


def test_o_que_comer_no_almoco(s, user, agora):
    diet.confirm(s, user, diet.save_pending(s, user, dieta(meta=1800), None).id)
    out = diet.meal_for(s, user, "almoco", agora)
    assert out == "Pela sua dieta:\nAlmoço (12h)\n4 col. arroz\n120 g frango"
    assert "não tem ceia" in diet.meal_for(s, user, "ceia", agora)


def test_sem_refeicao_dita_responde_a_proxima(s, user):
    diet.confirm(s, user, diet.save_pending(s, user, dieta(meta=1800), None).id)
    as_17h = datetime(2026, 11, 28, 17, 0, tzinfo=config.TZ)
    assert diet.meal_for(s, user, None, as_17h).startswith("Pela sua dieta:\nJantar")
    as_12h40 = datetime(2026, 11, 28, 12, 40, tzinfo=config.TZ)
    assert diet.meal_for(s, user, None, as_12h40).startswith("Pela sua dieta:\nAlmoço")


def com_opcoes():
    d = dieta()
    d.refeicoes.insert(1, RefeicaoDieta(tipo="cafe_da_manha", nome="Café da manhã (Crepeoca)", horario="7h",
                                        itens="tapioca 90g", kcal_estimado=640))
    return d


def test_opcoes_contam_uma_vez_na_meta_estimada():
    # 350 (1ª opção do café) + 600 + 450, e não 350 + 640 + ...
    assert diet.meta_from(com_opcoes()) == (1400, "estimada")


def test_opcoes_aparecem_agrupadas(s, user, agora):
    txt = diet.format_extracted(com_opcoes())
    assert "Café da manhã (7h) · escolha 1 de 2 opções" in txt
    assert "Opção 2 (Café da manhã (Crepeoca)) · ~640 kcal:\ntapioca 90g" in txt
    diet.confirm(s, user, diet.save_pending(s, user, com_opcoes(), None).id)
    out = diet.meal_for(s, user, "cafe_da_manha", agora)
    assert "escolha 1 de 2 opções" in out and "Opção 1" in out and "tapioca" in out


def test_peso_mostra_variacao(s, user):
    d1 = datetime(2026, 11, 20, 11, 0)
    assert diet.register_weight(s, user, 94.0, d1) == "Peso registrado: 94,0 kg"
    assert diet.register_weight(s, user, 92.6, d1 + timedelta(days=8)) == "Peso registrado: 92,6 kg (-1,4 kg desde 20/11)"
    hist = diet.weight_history(s, user)
    assert "28/11: 92,6 kg" in hist and "Variação no período: -1,4 kg" in hist
    assert user.peso_atual_kg == 92.6


def test_fluxo_peso_e_pergunta_pela_conversa(s, user, agora, lookup):
    diet.confirm(s, user, diet.save_pending(s, user, dieta(meta=1800), None).id)
    out = core.handle_text(s, user, "pesei 92,4", agora, Roteiro(I(acao="registrar_peso", peso_kg=92.4)), lookup)
    assert out == "Peso registrado: 92,4 kg"
    out = core.handle_text(s, user, "o que como no jantar?", agora, Roteiro(I(acao="pergunta_dieta", refeicao="jantar")), lookup)
    assert out.startswith("Pela sua dieta:\nJantar (19h)")
    assert "1.800" in core.day_summary(s, user, agora + timedelta(minutes=1))
