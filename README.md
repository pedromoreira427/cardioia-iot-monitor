# CardioIA IoT: monitor cardíaco vestível com edge computing e MQTT

**Pipeline IoT completo de um sinal de saúde: ESP32 captura e decide o alerta na borda, guarda até 4 h de leituras sem internet, publica via MQTT e alimenta um painel Node-RED e uma API REST com alertas por e-mail.**

[![testes](https://github.com/pedromoreira427/cardioia-iot-monitor/actions/workflows/testes.yml/badge.svg)](https://github.com/pedromoreira427/cardioia-iot-monitor/actions/workflows/testes.yml) ![ESP32](https://img.shields.io/badge/ESP32-E7352C?style=flat-square&logo=espressif&logoColor=white) ![C++](https://img.shields.io/badge/C++-00599C?style=flat-square&logo=cplusplus&logoColor=white) ![MQTT](https://img.shields.io/badge/MQTT-660066?style=flat-square&logo=mqtt&logoColor=white) ![Node--RED](https://img.shields.io/badge/Node----RED-8F0000?style=flat-square&logo=nodered&logoColor=white) ![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white) ![Flask](https://img.shields.io/badge/Flask-000000?style=flat-square&logo=flask&logoColor=white) ![pytest](https://img.shields.io/badge/pytest-0A9EDC?style=flat-square&logo=pytest&logoColor=white)

## ✨ Destaques

- **Edge computing:** a placa detecta taquicardia, bradicardia, febre e imobilidade e acende o alarme local mesmo sem rede.
- **Resiliência offline:** duas filas circulares em RAM (2.880 leituras + 360 alertas, amostra compactada em 16 bytes); ao reconectar, envia alertas primeiro e com o horário original.
- **Fog + cloud:** MQTT com Last Will, regras reaplicadas no Node-RED e painel no estilo monitor de beira de leito.
- **API REST em Flask** com classificação de risco e e-mail de alerta, coberta por **36 testes automatizados**.

![Dashboard com medidores](docs/img/dashboard_medidores_alerta.png)

---

## 📜 Descrição

O CardioIA IoT é um protótipo de monitor cardíaco vestível. A ideia é simular o caminho completo de um dado de saúde em IoT: **captura, processamento, transmissão, visualização e alerta**.

**Parte 1, borda (edge computing).** Um ESP32 no Wokwi lê três sensores:

- **DHT22**: temperatura e umidade;
- **botão de batimento**: cada toque é um batimento (também responde à tecla **B**). O firmware calcula o BPM pela média dos últimos intervalos;
- **MPU6050**: acelerômetro, usado para saber há quanto tempo o paciente está parado.

A própria placa decide se há alerta (taquicardia acima de 120 bpm, bradicardia abaixo de 50 bpm, febre a partir de 38 °C, ausência de movimento). O LED vermelho acende mesmo sem internet, porque o aviso ao paciente não pode depender da nuvem.

A conexão é simulada pela variável booleana `wifiConectado`, controlada por uma chave deslizante no circuito. Sem conexão, as amostras vão para duas filas circulares na RAM: uma para leituras normais (2.880 amostras, 4 horas a 1 amostra a cada 5 s) e outra só para alertas (360 amostras). Quando a conexão volta, os pendentes são enviados (alertas primeiro), impressos no Monitor Serial e apagados da memória. O SPIFFS não foi usado porque é volátil no Wokwi; o enunciado aceita o Monitor Serial como alternativa.

**Parte 2, névoa e nuvem (fog/cloud).** O ESP32 publica os dados via MQTT. Na demonstração uso o broker público da HiveMQ, porque o link do Wokwi é público e qualquer senha colada lá ficaria exposta. O firmware também compila com HiveMQ Cloud (TLS, porta 8883), com as credenciais num arquivo `segredos.h` que fica fora do Git. Um fluxo Node-RED assina os tópicos, confere de novo os limites (camada fog) e mostra um painel no estilo de monitor de beira de leito: cartões com os sinais vitais e o nível de cada um (normal, atenção, alerta, crítico), faixa de alarme com ícone e motivo, medidores (gauge) de FC e temperatura, status da placa (com Last Will), contador de amostras sincronizadas do buffer offline, histórico de alertas e gráficos de tendência de FC e temperatura.

**Ir Além 1.** API REST em Flask que recebe e consulta sinais vitais, com lógica de risco (normal, atenção, alerta, crítico) e e-mail de alerta simulado (arquivo `.eml` ou servidor SMTP local). Um cliente Python envia e consome os dados, inclusive repassando o que chega do MQTT.

**Ir Além 2.** Comparação entre regressão logística e uma rede de neurônios LIF (só NumPy) para classificar batimentos de ECG. Está num repositório separado: [ecg-spiking-neural-network](https://github.com/pedromoreira427/ecg-spiking-neural-network).

> ⚠️ Projeto acadêmico com dados simulados. Não deve ser usado para diagnóstico ou monitoramento real.

---

## 📁 Estrutura de pastas

```
cardioia-iot-monitor/
├── data/
│   ├── log_serial_wokwi*.txt    # Monitor Serial dos 3 testes no Wokwi
│   └── log_simulador_demo.txt   # saída do simulador Python (normal, alerta, offline, sync)
├── docs/
│   ├── img/                     # prints do dashboard
│   ├── relatorio_parte1_edge.md          # relatório da Parte 1
│   ├── relatorio_parte2_mqtt_dashboard.md # relatório da Parte 2
│   └── instalar_node_red_windows.md
├── src/
│   ├── esp32/
│   │   ├── sketch/sketch.ino        # firmware comentado (Parte 1 e 2)
│   │   ├── sketch/segredos.exemplo.h # modelo de credenciais (o segredos.h real não vai para o Git)
│   │   ├── diagram.json             # circuito do Wokwi
│   │   ├── libraries.txt            # bibliotecas do Wokwi
│   │   ├── platformio.ini           # build no VS Code
│   │   └── wokwi.toml               # simulação local com a extensão Wokwi
│   ├── node-red/
│   │   ├── flows.json               # fluxo e dashboard para importar
│   │   └── gerar_flows.py           # script que gera o flows.json
│   └── simulador/
│       └── simulador_esp32.py       # publica o mesmo JSON do ESP32 (para testes)
├── ir-alem/
│   └── ir-alem-1/                   # API REST, risco, e-mail e testes
├── .gitignore
└── README.md
```

---

## 📎 Links e observações

- **Projeto no Wokwi:** https://wokwi.com/projects/479243731777480705
- **Relatório da Parte 1 (edge e resiliência offline):** [docs/relatorio_parte1_edge.md](docs/relatorio_parte1_edge.md)
- **Relatório da Parte 2 (MQTT e dashboard):** [docs/relatorio_parte2_mqtt_dashboard.md](docs/relatorio_parte2_mqtt_dashboard.md)
- **Relatório do Ir Além 1:** [ir-alem/ir-alem-1/relatorio_ir_alem_1.md](ir-alem/ir-alem-1/relatorio_ir_alem_1.md)
- **Ir Além 2 (repositório separado):** https://github.com/pedromoreira427/ecg-spiking-neural-network
- **Vídeo do Ir Além 2 (YouTube, não listado):** https://youtu.be/9ytPMF_4ls8

**Sobre os prints:**

- `docs/img/wokwi_*.png`: ESP32 rodando no Wokwi ao lado do dashboard (circuito, normal, taquicardia e sync com febre).
- `docs/img/dashboard_medidores_*.png`: painel final, com os medidores (gauge), alimentado pelo simulador Python (`src/simulador/simulador_esp32.py`), que publica o mesmo JSON nos mesmos tópicos do ESP32.
- `docs/img/teste_simulador_*.jpg`: primeira versão do painel, usada para testar o fluxo.

![Dashboard com medidores](docs/img/dashboard_medidores_alerta.png)

![ESP32 no Wokwi e dashboard](docs/img/wokwi_3_dashboard_alerta.png)

### Decisões técnicas

- **Buffer em RAM com duas filas.** Fila circular descarta a amostra mais antiga quando enche: para monitor cardíaco o dado recente vale mais, e a placa nunca para de coletar. Alertas ficam numa fila separada para não serem atropelados por leituras normais.
- **Amostra de 16 bytes.** Temperatura como inteiro x10, umidade em % inteiro e BPM em 1 byte. A primeira versão, com 4.000 amostras de 20 bytes, não coube na DRAM do ESP32 (o linker recusou).
- **Horário reconstruído.** Cada amostra guarda os segundos desde o boot. Na hora do envio, o horário real é recalculado com o NTP. Funciona mesmo se a placa ligou sem internet.
- **Reconexão sem travar.** O MQTT tenta reconectar a cada 5 s sem bloquear o `loop()`, para a coleta não parar.
- **Last Will.** Se a placa cair sem avisar, o broker publica `offline` no tópico de status e o dashboard mostra.

### Tópicos MQTT

| Tópico | Conteúdo | QoS / retido |
|---|---|---|
| `cardioia/rm568262/paciente01/vitais` | amostra ao vivo, a cada 5 s | 0 |
| `cardioia/rm568262/paciente01/alertas` | só amostras com alerta | 0 |
| `cardioia/rm568262/paciente01/sync` | pendentes do buffer offline | 0 |
| `cardioia/rm568262/paciente01/status` | `online` / `offline` | 0, retido (o Last Will é QoS 1) |

O prefixo com o RM evita misturar com dados de outras pessoas no broker público.

### Formato do JSON

```json
{
  "id": "paciente01",
  "seq": 123,
  "ts": 1792780578,
  "up": 615,
  "temp": 36.6,
  "umid": 55.0,
  "bpm": 78,
  "semMov": 12,
  "alerta": false,
  "motivos": "",
  "origem": "live"
}
```

| Campo | Significado |
|---|---|
| `seq` | número sequencial da amostra (permite detectar buracos e reordenar) |
| `ts` | horário da leitura em epoch (0 se o relógio ainda não foi acertado pelo NTP) |
| `up` | segundos desde que a placa ligou |
| `bpm` | batimentos por minuto (0 = sem leitura de pulso) |
| `semMov` | segundos sem movimento |
| `motivos` | alertas separados por vírgula: `taquicardia`, `bradicardia`, `febre`, `sem_movimento` |
| `origem` | `live` (ao vivo) ou `buffer` (veio do armazenamento offline) |

### Resultados medidos

| Item | Valor |
|---|---|
| RAM usada pelo firmware (PlatformIO) | 97.956 bytes (29,9%) |
| Tamanho de cada amostra | 16 bytes |
| Fila de amostras normais | 2.880 (4 h com 1 amostra a cada 5 s) |
| Fila de alertas | 360 (30 min de alerta contínuo) |
| Testes automáticos do Ir Além 1 | 36 passando |
| Ir Além 2, acurácia no teste | regressão logística 78,3%, rede LIF 91,0% |

---

## 🔧 Como executar o código

### Parte 1 e 2 no Wokwi (navegador)

1. Crie um projeto ESP32 em [wokwi.com](https://wokwi.com).
2. Copie o conteúdo de `src/esp32/sketch/sketch.ino`, `src/esp32/diagram.json` e `src/esp32/libraries.txt` para as abas de mesmo nome.
3. Clique em Play. No Monitor Serial aparecem as linhas `[LIVE]`, `[OFFLINE]` e `[SYNC]`.
4. Para interagir: aperte o botão vermelho (ou a tecla **B** com o simulador em foco) para gerar batimentos; clique no DHT22 para mudar a temperatura; mexa nos controles do MPU6050 para gerar movimento; use a chave deslizante para ligar e desligar a "internet".

Não coloque credenciais no Wokwi web: o projeto fica público pelo link.

### Parte 1 e 2 no VS Code (PlatformIO + extensão Wokwi)

```bash
cd src/esp32
pio run
```

Depois abra o `diagram.json` no VS Code e inicie a simulação pela extensão Wokwi (ela usa o `wokwi.toml`).

Para usar o HiveMQ Cloud: copie `sketch/segredos.exemplo.h` para `sketch/segredos.h`, preencha e compile de novo. O `segredos.h` está no `.gitignore`.

### Dashboard Node-RED

Passo a passo para Windows em [docs/instalar_node_red_windows.md](docs/instalar_node_red_windows.md). Resumo: instalar Node-RED e `node-red-dashboard`, importar `src/node-red/flows.json`, fazer o Deploy e abrir http://127.0.0.1:1880/ui.

### Testar o dashboard sem o Wokwi

```bash
pip install paho-mqtt
python src/simulador/simulador_esp32.py
```

O cenário padrão passa por normal, taquicardia, período offline e sincronização. Outros cenários: `--cenario normal`, `taquicardia`, `febre` ou `parado`, com `--duracao` em segundos.

### Ir Além 1

Instruções em [ir-alem/ir-alem-1/README.md](ir-alem/ir-alem-1/README.md).

---

## 🎓 Contexto acadêmico

Projeto do curso de Inteligência Artificial da FIAP (CardioIA, Fase 3). O README partiu do modelo de repositório da FIAP (CC BY 4.0).

Tutora: Sabrina Otoni · Coordenador: André Godoi

## 👤 Autor

**Pedro Gustavo França Moreira** · [LinkedIn](https://www.linkedin.com/in/pedrogu-moreira) · [GitHub](https://github.com/pedromoreira427)

## 📄 Licença

Código sob licença [MIT](LICENSE).
