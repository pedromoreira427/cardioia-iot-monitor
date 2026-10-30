"""Testes das regras de risco: cada limite e cada combinação."""
import pytest

from risco import avaliar_risco, validar_amostra


def amostra(bpm=78, temp=36.6, sem_mov=10):
    return {"id": "p1", "bpm": bpm, "temp": temp, "semMov": sem_mov}


@pytest.mark.parametrize("bpm,temp,sem_mov,nivel", [
    (78, 36.6, 10, "normal"),
    (100, 36.6, 10, "normal"),      # 100 ainda é o limite de cima do normal
    (101, 36.6, 10, "atencao"),
    (120, 36.6, 10, "atencao"),     # exatamente 120 não dispara (regra é "> 120")
    (121, 36.6, 10, "alerta"),
    (50, 36.6, 10, "normal"),
    (49, 36.6, 10, "alerta"),       # bradicardia
    (0, 36.6, 10, "atencao"),       # sem leitura de pulso não é bradicardia
    (78, 37.5, 10, "atencao"),      # estado febril
    (78, 38.0, 10, "alerta"),       # febre começa em 38,0
    (78, 39.8, 10, "alerta"),       # febre alta
    (78, 36.6, 119, "normal"),
    (78, 36.6, 120, "alerta"),      # ausência de movimento
    (130, 38.5, 10, "critico"),     # febre + taquicardia
    (45, 36.6, 300, "critico"),     # parado + bradicardia
    (130, 36.6, 300, "critico"),    # parado + taquicardia
])
def test_niveis(bpm, temp, sem_mov, nivel):
    assert avaliar_risco(amostra(bpm, temp, sem_mov)).nivel == nivel


def test_motivos_acumulam():
    av = avaliar_risco(amostra(130, 38.5, 10))
    texto = " | ".join(av.motivos)
    assert "taquicardia" in texto and "febre" in texto and "febre com taquicardia" in texto


def test_so_alerta_e_critico_disparam_email():
    assert not avaliar_risco(amostra(108)).dispara_email
    assert avaliar_risco(amostra(130)).dispara_email
    assert avaliar_risco(amostra(130, 38.5)).dispara_email


@pytest.mark.parametrize("dados,trecho", [
    ({"bpm": 80, "temp": 36.5, "semMov": 1}, "id"),
    ({"id": "p1", "bpm": "80", "temp": 36.5, "semMov": 1}, "bpm"),
    ({"id": "p1", "bpm": True, "temp": 36.5, "semMov": 1}, "bpm"),
    ({"id": "p1", "bpm": 80, "temp": 52.0, "semMov": 1}, "temp fora"),
    ({"id": "p1", "bpm": 300, "temp": 36.5, "semMov": 1}, "bpm fora"),
    ({"id": "p1", "bpm": 80, "temp": 36.5, "semMov": -3}, "negativo"),
])
def test_validacao(dados, trecho):
    erros = validar_amostra(dados)
    assert erros and any(trecho in e for e in erros)


def test_amostra_do_esp32_e_valida():
    # JSON exatamente como o firmware publica
    esp = {"id": "paciente01", "seq": 12, "ts": 1792780578, "up": 60, "temp": 36.6, "umid": 55.0,
           "bpm": 78, "semMov": 4, "alerta": False, "motivos": "", "origem": "live"}
    assert validar_amostra(esp) == []
