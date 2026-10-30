"""Testes da API REST com o cliente de teste do Flask (sem subir servidor)."""
import pytest

import notificador
from api import create_app

CHAVE = {"X-API-Key": "chave-de-teste"}


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("CARDIOIA_API_KEY", "chave-de-teste")
    monkeypatch.setenv("EMAIL_MODO", "arquivo")
    monkeypatch.setattr(notificador, "PASTA_EMAILS", tmp_path / "emails")
    notificador.limpar_cooldown()
    app = create_app(str(tmp_path / "teste.db"))
    return app.test_client()


def amostra(seq, bpm=78, temp=36.6, sem_mov=5):
    return {"id": "paciente01", "seq": seq, "ts": 1792780578, "up": seq * 5,
            "bpm": bpm, "temp": temp, "umid": 55.0, "semMov": sem_mov}


def test_saude_sem_chave(cliente):
    assert cliente.get("/api/v1/saude").json["status"] == "ok"


def test_sem_chave_retorna_401(cliente):
    assert cliente.post("/api/v1/vitais", json=amostra(1)).status_code == 401
    assert cliente.get("/api/v1/vitais").status_code == 401


def test_post_normal_nao_envia_email(cliente):
    r = cliente.post("/api/v1/vitais", json=amostra(1), headers=CHAVE)
    assert r.status_code == 201
    assert r.json["avaliacao"]["nivel"] == "normal"
    assert r.json["email"]["enviado"] is False


def test_post_alerta_gera_eml(cliente, tmp_path):
    r = cliente.post("/api/v1/vitais", json=amostra(2, bpm=135), headers=CHAVE)
    assert r.status_code == 201 and r.json["email"]["enviado"] is True
    emls = list((tmp_path / "emails").glob("*.eml"))
    assert len(emls) == 1
    conteudo = emls[0].read_text(encoding="utf-8")
    assert "Subject: [CardioIA][ALERTA] paciente01" in conteudo


def test_cooldown_evita_email_repetido(cliente, tmp_path):
    cliente.post("/api/v1/vitais", json=amostra(3, bpm=135), headers=CHAVE)
    r = cliente.post("/api/v1/vitais", json=amostra(4, bpm=138), headers=CHAVE)
    assert r.json["email"]["enviado"] is False and "cooldown" in r.json["email"]["motivo"]
    assert len(list((tmp_path / "emails").glob("*.eml"))) == 1


def test_problema_novo_avisa_mesmo_no_cooldown(cliente, tmp_path):
    cliente.post("/api/v1/vitais", json=amostra(20, bpm=135), headers=CHAVE)
    r = cliente.post("/api/v1/vitais", json=amostra(21, temp=38.4), headers=CHAVE)
    assert r.json["email"]["enviado"] is True   # febre é novidade, não pode esperar
    assert len(list((tmp_path / "emails").glob("*.eml"))) == 2


def test_critico_tem_prioridade_alta(cliente, tmp_path):
    r = cliente.post("/api/v1/vitais", json=amostra(5, bpm=130, temp=38.7), headers=CHAVE)
    assert r.json["avaliacao"]["nivel"] == "critico"
    eml = next((tmp_path / "emails").glob("*.eml")).read_text(encoding="utf-8")
    assert "X-Priority: 1" in eml


def test_duplicada_e_ignorada(cliente):
    assert cliente.post("/api/v1/vitais", json=amostra(6), headers=CHAVE).status_code == 201
    r = cliente.post("/api/v1/vitais", json=amostra(6), headers=CHAVE)
    assert r.status_code == 200 and "duplicada" in r.json["mensagem"]
    assert len(cliente.get("/api/v1/vitais", headers=CHAVE).json) == 1


def test_invalida_retorna_422(cliente):
    r = cliente.post("/api/v1/vitais", json=amostra(7, temp=55.0), headers=CHAVE)
    assert r.status_code == 422 and r.json["detalhes"]
    r = cliente.post("/api/v1/vitais", data="isto não é json", headers=CHAVE)
    assert r.status_code == 400


def test_consultas(cliente):
    for i, bpm in enumerate([78, 135, 80, 44], 10):
        cliente.post("/api/v1/vitais", json=amostra(i, bpm=bpm), headers=CHAVE)
    todas = cliente.get("/api/v1/vitais?limite=2", headers=CHAVE).json
    assert len(todas) == 2 and todas[0]["bpm"] == 44          # mais recente primeiro
    alertas = cliente.get("/api/v1/alertas?paciente=paciente01", headers=CHAVE).json
    assert {a["bpm"] for a in alertas} == {135, 44}
    uma = cliente.get(f"/api/v1/vitais/{todas[0]['id']}", headers=CHAVE).json
    assert uma["motivos"] == ["bradicardia (44 bpm < 50)"]
    assert cliente.get("/api/v1/vitais/9999", headers=CHAVE).status_code == 404
    res = cliente.get("/api/v1/pacientes/paciente01/resumo", headers=CHAVE).json
    assert res["total"] == 4 and res["alertas"] == 2 and res["bpm_max"] == 135
