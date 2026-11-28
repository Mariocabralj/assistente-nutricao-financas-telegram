"""Partes do bot que não dependem do Telegram."""
import bot


def test_mesma_atualizacao_so_e_processada_uma_vez():
    vistos = bot.RecentIds(limite=3)
    assert vistos.novo(10) and not vistos.novo(10)  # reenvio do Telegram é ignorado
    assert vistos.novo(11) and vistos.novo(12) and vistos.novo(13)
    assert vistos.novo(10)  # saiu da memória curta: limite respeitado


def test_texto_longo_e_quebrado_sem_partes_vazias():
    texto = ("linha\n" * 900) + "\n\n\n"
    partes = bot._chunks(texto)
    assert all(len(p) <= 4000 and p.strip() for p in partes)
    assert "".join(partes).count("linha") == 900
