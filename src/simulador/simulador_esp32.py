"""
Simulador do ESP32 em Python.

Publica no broker exatamente o mesmo JSON e os mesmos tópicos do firmware.
Serve para testar o dashboard Node-RED e a API do Ir Além 1 sem precisar
abrir o Wokwi. Não substitui o ESP32 na entrega: é uma ferramenta de teste.

Uso:
    python simulador_esp32.py                    # cenário "demo" (normal, alerta, offline e sync)
    python simulador_esp32.py --cenario normal --duracao 60
    python simulador_esp32.py --cenario taquicardia
"""
import argparse
import json
import random
import time

import paho.mqtt.client as mqtt

BROKER = "broker.hivemq.com"
PORTA = 1883
BASE = "cardioia/rm568262/paciente01"
INTERVALO_S = 5  # mesmo intervalo do firmware

# Mesmos limites do firmware
LIM_TAQUI, LIM_BRADI, LIM_FEBRE, LIM_SEM_MOV = 120, 50, 38.0, 120


def avaliar(temp, bpm, sem_mov):
    motivos = []
    if bpm > LIM_TAQUI:
        motivos.append("taquicardia")
    if 0 < bpm < LIM_BRADI:
        motivos.append("bradicardia")
    if temp >= LIM_FEBRE:
        motivos.append("febre")
    if sem_mov >= LIM_SEM_MOV:
        motivos.append("sem_movimento")
    return motivos


def gerar_amostra(seq, inicio, cenario):
    """Gera uma leitura plausível para o cenário pedido."""
    up = int(time.time() - inicio)
    temp = random.gauss(36.6, 0.1)
    bpm = int(random.gauss(78, 3))
    sem_mov = random.randint(0, 20)
    if cenario == "taquicardia":
        bpm = int(random.gauss(135, 4))
    elif cenario == "febre":
        temp = random.gauss(38.6, 0.1)
    elif cenario == "parado":
        sem_mov = 130 + up % 60
    motivos = avaliar(temp, bpm, sem_mov)
    return {
        "id": "paciente01", "seq": seq, "ts": int(time.time()), "up": up,
        "temp": round(temp, 1), "umid": float(random.randint(50, 60)), "bpm": bpm,
        "semMov": sem_mov, "alerta": bool(motivos), "motivos": ",".join(motivos),
        "origem": "live",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cenario", default="demo",
                    choices=["demo", "normal", "taquicardia", "febre", "parado"])
    ap.add_argument("--duracao", type=int, default=0, help="segundos (0 = roteiro do demo ou infinito)")
    args = ap.parse_args()

    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"cardioia-sim-{random.randint(0, 99999)}")
    cli.will_set(f"{BASE}/status", "offline", qos=1, retain=True)
    cli.connect(BROKER, PORTA, keepalive=30)
    cli.loop_start()
    cli.publish(f"{BASE}/status", "online", qos=1, retain=True)

    # Roteiro do demo: (cenário, número de amostras, online?)
    if args.cenario == "demo":
        roteiro = [("normal", 6, True), ("taquicardia", 4, True), ("febre", 3, False),
                   ("normal", 3, False), ("normal", 4, True)]
    else:
        n = max(1, args.duracao // INTERVALO_S) if args.duracao else 10**9
        roteiro = [(args.cenario, n, True)]

    inicio = time.time()
    seq = 0
    pendentes = []
    for cenario, n, online in roteiro:
        for _ in range(n):
            seq += 1
            a = gerar_amostra(seq, inicio, cenario)
            if online:
                # Voltou a ficar online: primeiro esvazia o buffer (alertas antes)
                if pendentes:
                    cli.publish(f"{BASE}/status", "online", qos=1, retain=True)
                    pendentes.sort(key=lambda p: not p["alerta"])
                    for p in pendentes:
                        p["origem"] = "buffer"
                        cli.publish(f"{BASE}/sync", json.dumps(p), qos=1)
                        print("[SYNC]", json.dumps(p))
                    pendentes.clear()
                cli.publish(f"{BASE}/vitais", json.dumps(a), qos=0)
                if a["alerta"]:
                    cli.publish(f"{BASE}/alertas", json.dumps(a), qos=1)
                print("[LIVE]", json.dumps(a))
            else:
                if not pendentes:
                    cli.publish(f"{BASE}/status", "offline", qos=1, retain=True)
                pendentes.append(a)
                print(f"[OFFLINE] #{seq} guardada ({len(pendentes)} pendentes)")
            time.sleep(INTERVALO_S)

    cli.publish(f"{BASE}/status", "offline", qos=1, retain=True)
    time.sleep(1)
    cli.loop_stop()
    cli.disconnect()


if __name__ == "__main__":
    main()
