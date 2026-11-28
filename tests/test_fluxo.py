"""Fluxo completo de mensagens, com o modelo simulado (não gasta API)."""
from repo.models import Activity, Event, FoodItem, PendingQuestion, Transaction
import core
from interpreter import Atividade, Consulta, Interpretacao, ItemComida, OperacaoCategoria, Quando, Transacao


def I(acao="registrar", itens=(), atividades=(), transacoes=(), pergunta=None, refeicao=None, dias_atras=0,
      periodo=None, peso_kg=None, consulta=None, categoria_op=None, resposta=None):
    return Interpretacao(acao=acao, itens=list(itens), atividades=list(atividades), transacoes=list(transacoes),
                         refeicao=refeicao, peso_kg=peso_kg, consulta=consulta, categoria_op=categoria_op,
                         quando=Quando(dias_atras=dias_atras, periodo=periodo, hora=None),
                         pergunta=pergunta, resposta=resposta)


def item(nome, qtd=None, un=None, marca=None, kcal=None):
    return ItemComida(nome=nome, marca=marca, quantidade=qtd, unidade=un, kcal_por_unidade_informado=kcal)


def treino(tipo="jiu_jitsu", minutos=None, intensidade=None, desc="Jiu-jitsu"):
    return Atividade(tipo=tipo, descricao=desc, duracao_min=minutos, intensidade=intensidade)


def gasto(valor, desc, cat, pag=None, tipo="gasto"):
    return Transacao(tipo=tipo, valor=valor, descricao=desc, categoria=cat, forma_pagamento=pag)


class Roteiro:
    """Devolve as interpretações na ordem e guarda o que o 'modelo' recebeu."""
    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.recebido = []

    def __call__(self, conversa, agora, ultimo, categorias=None):
        self.recebido.append((conversa, ultimo, categorias))
        return self.respostas.pop(0)


def vivos(s, cls):
    return s.query(cls).filter(cls.deleted_at.is_(None)).all()


def test_mcdonalds_registra_e_mostra_total(s, user, agora, lookup):
    interp = Roteiro(I(itens=[item("queijo quente", 2, "unidade", "McDonald's"),
                              item("torta de banana", 1, "unidade", "McDonald's"),
                              item("batata frita", 1, "porção pequena", "McDonald's")]))
    out = core.handle_text(s, user, "Tô no McDonald's...", agora, interp, lookup)
    assert out.startswith("Registrei:")
    assert "2× queijo quente (McDonald's): 600 kcal" in out
    assert "Total da refeição: 1.070 kcal" in out
    assert "Hoje: 1.070 de 2.000 kcal (faltam 930)" in out
    assert len(vivos(s, FoodItem)) == 3
    assert "Delivery" in interp.recebido[0][2]  # o modelo recebe as categorias do usuário


def test_pizza_do_ifood_registra_comida_e_gasto_juntos(s, user, agora, lookup):
    interp = Roteiro(
        I(itens=[item("pizza")], transacoes=[gasto(37, "iFood pizza", "Delivery")], pergunta="Quantas fatias de pizza?"),
        I(itens=[item("pizza", 2, "fatia")], transacoes=[gasto(37, "iFood pizza", "Delivery")]),
    )
    out1 = core.handle_text(s, user, "Gastei 37 reais de iFood comendo uma pizza", agora, interp, lookup)
    assert out1 == "Quantas fatias de pizza?"
    assert s.query(Event).count() == 0 and lookup.chamadas == []
    out2 = core.handle_text(s, user, "duas", agora, interp, lookup)
    assert "Pergunta do bot: Quantas fatias" in interp.recebido[1][0]
    assert "2 fatias de pizza: 560 kcal" in out2
    assert "• Gasto R$ 37,00 · Delivery · iFood pizza" in out2
    assert "Gastos em novembro: R$ 37,00" in out2
    assert s.query(PendingQuestion).count() == 0
    # /desfazer apaga as duas coisas
    assert core.undo(s, user) == "Desfeito: pizza, iFood pizza R$ 37,00."
    assert vivos(s, FoodItem) == [] and vivos(s, Transaction) == []


def test_modelo_esquece_de_perguntar_o_codigo_pergunta(s, user, agora, lookup):
    out = core.handle_text(s, user, "comi pizza e paguei o uber", agora,
                           Roteiro(I(itens=[item("pizza")], transacoes=[gasto(None, "Uber", "Transporte")])), lookup)
    assert out.startswith("Me diz quanto de pizza") and "o valor de Uber" in out
    assert s.query(FoodItem).count() == 0 and s.query(Transaction).count() == 0


def test_atividade_sem_peso_pergunta_e_usa_a_resposta(s, user, agora, lookup):
    interp = Roteiro(
        I(atividades=[treino(minutos=90, intensidade="intensa")]),
        I(atividades=[treino(minutos=90, intensidade="intensa")], peso_kg=90),
    )
    assert "seu peso atual" in core.handle_text(s, user, "Treinei jiu-jitsu hoje, uma hora e meia.", agora, interp, lookup)
    out = core.handle_text(s, user, "90 kg", agora, interp, lookup)
    # (10,3 − 1) × 90 kg × 1,5 h = 1.255,5
    assert "• Jiu-jitsu 90 min (intensa): −1.256 kcal" in out
    assert "Com atividades (−1.256 kcal): saldo -1.256" in out
    assert "Peso registrado: 90,0 kg" in out
    assert vivos(s, Activity)[0].peso_usado_kg == 90


def test_correcao_substitui_ultimo_registro(s, user, agora, lookup):
    interp = Roteiro(
        I(itens=[item("pizza", 2, "fatia")], refeicao="jantar"),
        I(acao="corrigir_ultimo", itens=[item("pizza", 3, "fatia")]),
    )
    core.handle_text(s, user, "comi 2 fatias de pizza", agora, interp, lookup)
    out = core.handle_text(s, user, "Na verdade foram três fatias, não duas.", agora, interp, lookup)
    assert "2 fatias de pizza" in interp.recebido[1][1]
    assert out.startswith("Corrigido:") and "3 fatias de pizza: 840 kcal" in out
    itens = vivos(s, FoodItem)
    assert len(itens) == 1 and itens[0].quantidade == 3 and itens[0].refeicao == "jantar"
    assert s.query(Event).count() == 1 and len(lookup.chamadas) == 1


def test_corrigir_categoria_do_ultimo_gasto(s, user, agora, lookup):
    interp = Roteiro(I(transacoes=[gasto(120, "Mercado", "Outros", "debito")]),
                     I(acao="corrigir_ultimo", transacoes=[gasto(120, "Mercado", "Mercado", "debito")]))
    core.handle_text(s, user, "Paguei 120 de mercado no débito.", agora, interp, lookup)
    out = core.handle_text(s, user, "o último gasto foi Mercado", agora, interp, lookup)
    assert "Gasto R$ 120,00 · Mercado · Mercado (débito)" in out
    assert "Mercado (débito)" in interp.recebido[1][1]
    assert len(vivos(s, Transaction)) == 1


def test_desfazer_com_pergunta_pendente_cancela_a_pergunta(s, user, agora, lookup):
    core.handle_text(s, user, "comi pizza", agora, Roteiro(I(itens=[item("pizza")])), lookup)
    assert core.undo(s, user).startswith("Cancelei a pergunta pendente")
    assert s.query(PendingQuestion).count() == 0


def test_retroativo_conta_no_dia_certo(s, user, agora, lookup):
    interp = Roteiro(I(itens=[item("cerveja", 2, "lata")], dias_atras=1, periodo="noite"))
    out = core.handle_text(s, user, "Ontem à noite tomei duas latas de cerveja.", agora, interp, lookup)
    assert "Dia 27/11: 300 de 2.000 kcal" in out
    assert "Hoje: 0 de 2.000" in core.day_summary(s, user, agora)


def test_foto_mostra_o_que_viu_e_so_grava_depois_de_confirmar(s, user, agora, lookup):
    out = core.start_from_photo(s, user, "prato", "pizza: ~2 fatias", "", None)
    assert out.startswith("Vi na foto:\npizza: ~2 fatias") and "Confere as quantidades?" in out
    assert s.query(FoodItem).count() == 0
    interp = Roteiro(I(itens=[item("pizza", 2, "fatia")]))
    out = core.handle_text(s, user, "isso", agora, interp, lookup)
    assert interp.recebido[0][0].startswith("[Foto de prato]")
    assert "2 fatias de pizza: 560 kcal" in out
    assert s.query(Event).one().tipo_entrada == "foto"


def test_rotulo_informado_vira_verdade_no_cache(s, user, agora, lookup):
    out = core.handle_text(s, user, "comi 1 fatia, o rótulo diz 200 kcal", agora,
                           Roteiro(I(itens=[item("pizza", 1, "fatia", kcal=200)])), lookup)
    assert "1 fatia de pizza: 200 kcal" in out and "informado pelo usuário" in out


def test_consultas(s, user, agora, lookup):
    core.handle_text(s, user, "x", agora, Roteiro(I(itens=[item("pizza", 10, "fatia")],
                                                    transacoes=[gasto(50, "iFood", "Delivery")])), lookup)
    sem = core.handle_text(s, user, "quanto passei essa semana?", agora, Roteiro(I(
        acao="consultar", consulta=Consulta(assunto="nutricao", periodo="semana_atual", categoria=None, comparar_anterior=False))), lookup)
    assert "1 dia(s) com registro" in sem and "Saldo acumulado vs. meta: +800 kcal" in sem
    fin_out = core.handle_text(s, user, "delivery no mês vs passado?", agora, Roteiro(I(
        acao="consultar", consulta=Consulta(assunto="financas", periodo="mes_atual", categoria="delivery", comparar_anterior=True))), lookup)
    assert fin_out == "Delivery em novembro: R$ 50,00\nOutubro: R$ 0,00 (sem base no período anterior)"


def test_categorias(s, user, agora, lookup):
    out = core.handle_text(s, user, "cria a categoria Pets", agora, Roteiro(I(
        acao="categoria", categoria_op=OperacaoCategoria(op="criar", nome="Pets", novo_nome=None, tipo="gasto"))), lookup)
    assert out == "Categoria criada: Pets (gasto)."
    out = core.handle_text(s, user, "renomeia Delivery para iFood", agora, Roteiro(I(
        acao="categoria", categoria_op=OperacaoCategoria(op="renomear", nome="delivery", novo_nome="iFood", tipo=None))), lookup)
    assert out.startswith("Categoria renomeada: Delivery → iFood")
    assert "Pets" in core.handle_text(s, user, "categorias?", agora, Roteiro(I(acao="categoria")), lookup)
