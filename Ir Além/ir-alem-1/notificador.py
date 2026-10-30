"""
Disparo (simulado) de e-mail de alerta.

Dois modos, escolhidos pela variável de ambiente EMAIL_MODO:
    arquivo (padrão) -> monta o e-mail completo e grava como .eml em saida/emails/.
                        O .eml abre no Outlook/Thunderbird e prova o conteúdo.
    smtp             -> envia de verdade por SMTP para um servidor local de teste
                        (ex.: python -m aiosmtpd -n -l localhost:1025). Nada sai
                        para a internet.

Não existe senha no código. Se um dia for usado com um servidor real, usuário
e senha vêm de variáveis de ambiente (arquivo .env fora do Git).
"""
import os
import smtplib
import time
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

PASTA_EMAILS = Path(__file__).parent / "saida" / "emails"

# Evita mandar 50 e-mails iguais para a equipe durante uma taquicardia longa:
# o mesmo paciente com o mesmo conjunto de problemas só gera novo e-mail depois
# deste intervalo. Um problema diferente (ex.: febre depois de taquicardia)
# avisa na hora, porque é informação nova para a equipe.
COOLDOWN_S = int(os.getenv("EMAIL_COOLDOWN_S", "600"))
_ultimo_envio: dict = {}


def _config() -> dict:
    return {
        "modo": os.getenv("EMAIL_MODO", "arquivo"),
        "host": os.getenv("SMTP_HOST", "localhost"),
        "porta": int(os.getenv("SMTP_PORTA", "1025")),
        "usuario": os.getenv("SMTP_USUARIO", ""),
        "senha": os.getenv("SMTP_SENHA", ""),
        "remetente": os.getenv("EMAIL_REMETENTE", "alertas@cardioia.local"),
        "destino": os.getenv("EMAIL_DESTINO", "plantao-cardiologia@cardioia.local"),
    }


def montar_email(amostra: dict, avaliacao: dict, cfg: dict) -> EmailMessage:
    nivel = avaliacao["nivel"].upper()
    quando = datetime.fromtimestamp(amostra["ts"]) if amostra.get("ts") else datetime.now()
    msg = EmailMessage()
    msg["Subject"] = f"[CardioIA][{nivel}] {amostra['id']}: {', '.join(avaliacao['motivos'])}"
    msg["From"] = cfg["remetente"]
    msg["To"] = cfg["destino"]
    msg["Date"] = quando.strftime("%a, %d %b %Y %H:%M:%S -0300")
    if nivel == "CRITICO":
        msg["X-Priority"] = "1"  # aparece como "alta prioridade" nos clientes de e-mail
    corpo = [
        f"Alerta automático do CardioIA - nível {nivel}",
        "",
        f"Paciente: {amostra['id']}",
        f"Horário da leitura: {quando:%d/%m/%Y %H:%M:%S}",
        f"Frequência cardíaca: {amostra['bpm']} bpm",
        f"Temperatura: {amostra['temp']:.1f} °C",
        f"Tempo sem movimento: {int(amostra['semMov'])} s",
        "",
        "Motivos:",
        *[f"  - {m}" for m in avaliacao["motivos"]],
        "",
        "Mensagem gerada automaticamente (projeto acadêmico, dados simulados).",
        "Não substitui avaliação médica.",
    ]
    msg.set_content("\n".join(corpo))
    return msg


def notificar(amostra: dict, avaliacao: dict) -> dict:
    """Decide se envia, envia (ou grava) e devolve o que aconteceu."""
    if not avaliacao.get("dispara_email"):
        return {"enviado": False, "motivo": "nível sem e-mail"}

    chave = (amostra["id"], tuple(sorted(avaliacao.get("codigos", []))))
    agora = time.time()
    if agora - _ultimo_envio.get(chave, 0) < COOLDOWN_S:
        return {"enviado": False, "motivo": f"cooldown de {COOLDOWN_S} s"}

    cfg = _config()
    msg = montar_email(amostra, avaliacao, cfg)

    if cfg["modo"] == "smtp":
        with smtplib.SMTP(cfg["host"], cfg["porta"], timeout=10) as servidor:
            if cfg["usuario"]:  # só para servidor real; a senha vem do ambiente
                servidor.starttls()
                servidor.login(cfg["usuario"], cfg["senha"])
            servidor.send_message(msg)
        destino = f"smtp://{cfg['host']}:{cfg['porta']}"
    else:
        PASTA_EMAILS.mkdir(parents=True, exist_ok=True)
        nome = f"{datetime.now():%Y%m%d_%H%M%S_%f}_{amostra['id']}_{avaliacao['nivel']}.eml"
        caminho = PASTA_EMAILS / nome
        caminho.write_bytes(bytes(msg))
        destino = str(caminho)

    _ultimo_envio[chave] = agora
    return {"enviado": True, "destino": destino, "assunto": msg["Subject"]}


def limpar_cooldown() -> None:
    """Usado nos testes para começar sempre do zero."""
    _ultimo_envio.clear()
