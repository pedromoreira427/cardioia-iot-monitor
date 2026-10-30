"""Testa o modo SMTP de verdade, com um servidor SMTP local (aiosmtpd).

Nada sai da máquina: o servidor só guarda as mensagens numa lista.
"""
import socket

import pytest

import notificador
from risco import avaliar_risco

controller = pytest.importorskip("aiosmtpd.controller")


class Caixa:
    def __init__(self):
        self.mensagens = []

    async def handle_DATA(self, server, session, envelope):
        self.mensagens.append(envelope)
        return "250 OK"


def porta_livre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_envio_smtp_local(monkeypatch):
    caixa = Caixa()
    porta = porta_livre()
    ctl = controller.Controller(caixa, hostname="127.0.0.1", port=porta)
    ctl.start()
    try:
        monkeypatch.setenv("EMAIL_MODO", "smtp")
        monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
        monkeypatch.setenv("SMTP_PORTA", str(porta))
        notificador.limpar_cooldown()
        dados = {"id": "paciente01", "bpm": 140, "temp": 36.8, "semMov": 3, "ts": 1792780578}
        res = notificador.notificar(dados, avaliar_risco(dados).to_dict())
    finally:
        ctl.stop()
    assert res["enviado"] is True
    assert len(caixa.mensagens) == 1
    env = caixa.mensagens[0]
    assert env.rcpt_tos == ["plantao-cardiologia@cardioia.local"]
    assert b"taquicardia" in env.content
