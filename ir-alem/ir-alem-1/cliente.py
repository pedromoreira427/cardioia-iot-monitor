"""
Cliente REST do CardioIA (Ir Além 1).

Faz os dois lados pedidos na atividade:
    envio     -> POST /api/v1/vitais com as amostras
    consumo   -> GET das amostras, dos alertas e do resumo do paciente

Modos:
    python cliente.py simular            # envia um roteiro de cenários e depois consulta
    python cliente.py mqtt --duracao 120 # escuta o broker (ESP32 do Wokwi ou simulador) e repassa para a API
    python cliente.py consultar          # só faz as consultas GET

A chave da API vem da variável CARDIOIA_API_KEY (ou do .env), igual à API.
"""
import argparse
import json
import os
import time

import requests

import api  # só para reaproveitar o leitor de .env e a chave padrão de desenvolvimento

api.carregar_env()
URL = os.getenv("CARDIOIA_API_URL", "http://127.0.0.1:5000/api/v1")
HEADERS = {"X-API-Key": os.getenv("CARDIOIA_API_KEY", api.CHAVE_PADRAO_DEV),
           "Accept": "application/json"}
PACIENTE = "paciente01"


def requisitar(metodo: str, caminho: str, tentativas: int = 3, **kwargs) -> requests.Response:
    """Requisição com nova tentativa em caso de falha de rede.

    Numa automação (RPA) a API pode estar reiniciando ou a rede oscilar.
    Desistir na primeira falha perderia o dado; tentar infinitamente travaria
    o robô. Três tentativas com espera crescente é o meio-termo.
    """
    for i in range(1, tentativas + 1):
        try:
            return requests.request(metodo, URL + caminho, headers=HEADERS, timeout=5, **kwargs)
        except requests.ConnectionError:
            if i == tentativas:
                raise
            espera = 2 ** i
            print(f"  API fora do ar, nova tentativa em {espera} s ({i}/{tentativas})")
            time.sleep(espera)


def enviar(amostra: dict) -> dict:
    r = requisitar("POST", "/vitais", json=amostra)
    corpo = r.json()
    av = corpo.get("avaliacao", {})
    email = corpo.get("email", {})
    situacao = "e-mail ENVIADO" if email.get("enviado") else f"sem e-mail ({email.get('motivo', '-')})"
    print(f"POST /vitais -> {r.status_code} | bpm={amostra['bpm']} temp={amostra['temp']} "
          f"semMov={amostra['semMov']} | nível={av.get('nivel')} | {situacao}")
    if r.status_code >= 400:
        print("  resposta:", corpo)
    return corpo


def amostra(seq: int, bpm: int, temp: float, sem_mov: int) -> dict:
    return {"id": PACIENTE, "seq": seq, "ts": int(time.time()), "up": seq * 5, "bpm": bpm,
            "temp": temp, "umid": 55.0, "semMov": sem_mov, "origem": "cliente"}


def modo_simular() -> None:
    # Roteiro que passa por todas as regras de risco (inclusive os casos de borda)
    roteiro = [
        ("normal", 78, 36.6, 10),
        ("normal", 82, 36.7, 4),
        ("atenção: frequência elevada", 108, 36.8, 3),
        ("taquicardia", 134, 36.9, 2),
        ("taquicardia repetida (cooldown do e-mail)", 138, 37.0, 2),
        ("febre", 88, 38.4, 15),
        ("crítico: febre + taquicardia", 131, 38.6, 5),
        ("ausência de movimento", 72, 36.5, 150),
        ("crítico: parado + bradicardia", 44, 36.2, 300),
        ("sem leitura de pulso", 0, 36.6, 8),
    ]
    base = int(time.time()) % 100000  # seq diferente a cada execução (evita duplicata)
    print(f"== Enviando {len(roteiro)} amostras para {URL} ==")
    for i, (nome, bpm, temp, sem_mov) in enumerate(roteiro, 1):
        print(f"\n[{i}] {nome}")
        enviar(amostra(base + i, bpm, temp, sem_mov))

    print("\n== Reenviando a última amostra (simula sync duplicado do ESP32) ==")
    enviar(amostra(base + len(roteiro), 0, 36.6, 8))

    print("\n== Amostra inválida (temperatura impossível) ==")
    enviar(amostra(base + 99, 80, 52.0, 1))
    modo_consultar()


def modo_consultar() -> None:
    print("\n== GET /alertas ==")
    alertas = requisitar("GET", f"/alertas?paciente={PACIENTE}").json()
    for a in alertas[:8]:
        print(f"  #{a['id']} {a['nivel']:8} {', '.join(a['motivos'])}")
    print(f"  ({len(alertas)} alertas no total)")

    print("\n== GET /vitais?limite=3 ==")
    for a in requisitar("GET", f"/vitais?paciente={PACIENTE}&limite=3").json():
        print(f"  #{a['id']} bpm={a['bpm']} temp={a['temp']} nível={a['nivel']}")

    print("\n== GET /pacientes/paciente01/resumo ==")
    print(" ", json.dumps(requisitar("GET", f"/pacientes/{PACIENTE}/resumo").json(), ensure_ascii=False))


def modo_mqtt(duracao: int) -> None:
    """Ponte MQTT -> REST: o que o ESP32 publica vira POST na API."""
    import paho.mqtt.client as mqtt

    base = "cardioia/rm568262/paciente01"

    def ao_receber(_cli, _ud, msg):
        try:
            enviar(json.loads(msg.payload))
        except (ValueError, requests.RequestException) as e:
            print("  falha ao repassar:", e)

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    cli.on_message = ao_receber
    cli.connect("broker.hivemq.com", 1883, keepalive=30)
    cli.subscribe([(f"{base}/vitais", 0), (f"{base}/sync", 1)])
    print(f"Escutando {base}/vitais e /sync por {duracao} s...")
    cli.loop_start()
    time.sleep(duracao)
    cli.loop_stop()
    modo_consultar()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("modo", choices=["simular", "mqtt", "consultar"])
    ap.add_argument("--duracao", type=int, default=60)
    args = ap.parse_args()
    if args.modo == "simular":
        modo_simular()
    elif args.modo == "mqtt":
        modo_mqtt(args.duracao)
    else:
        modo_consultar()
