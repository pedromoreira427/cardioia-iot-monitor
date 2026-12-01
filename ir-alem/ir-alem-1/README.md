# CardioIA Fase 3 | Ir Além 1: REST e e-mail (RPA)

Sistema que recebe sinais vitais por uma API REST, avalia o risco e dispara um e-mail de alerta quando precisa. Um cliente Python envia e consulta os dados, e também pode repassar para a API o que o ESP32 publica no MQTT.

- Aluno: Pedro Gustavo França Moreira (RM 568262)
- Relatório: [relatorio_ir_alem_1.md](relatorio_ir_alem_1.md)
- Logs das execuções: [logs/](logs/)

> ⚠️ Projeto acadêmico com dados simulados. Nenhum e-mail sai para a internet.

## 📁 Arquivos

| Arquivo | O que faz |
|---|---|
| `api.py` | API REST em Flask, dados em SQLite (`cardioia.db`, criado sozinho) |
| `risco.py` | regras de risco: taquicardia, bradicardia, febre, ausência de movimento e combinações |
| `notificador.py` | monta o e-mail e grava como `.eml` ou envia por SMTP local, com cooldown |
| `cliente.py` | cliente REST: envia (POST) e consulta (GET); modo ponte MQTT para REST |
| `tests/` | testes com pytest (regras, API e envio SMTP com servidor local) |
| `.env.exemplo` | modelo de configuração (copiar para `.env`, que fica fora do Git) |
| `logs/` | saída real do pytest, do cliente e exemplos de `.eml` gerados |

## 🧮 Níveis de risco

| Nível | Quando | E-mail? |
|---|---|---|
| normal | sinais dentro dos limites | não |
| atencao | 101 a 120 bpm, 37,5 a 37,9 °C ou sem leitura de pulso | não |
| alerta | mais de 120 bpm, menos de 50 bpm, 38 °C ou mais, parado há 120 s ou mais | sim |
| critico | febre com taquicardia, ou parado com frequência cardíaca anormal | sim, com prioridade alta |

O mesmo conjunto de problemas do mesmo paciente só gera novo e-mail depois de 600 s (cooldown). Um problema diferente avisa na hora.

## 🌐 Rotas da API

Todas as rotas, menos `/saude`, pedem o cabeçalho `X-API-Key` com o valor de `CARDIOIA_API_KEY`.

| Método | Rota | O que faz |
|---|---|---|
| GET | `/api/v1/saude` | a API está no ar? |
| POST | `/api/v1/vitais` | recebe uma amostra, avalia o risco e dispara e-mail se precisar |
| GET | `/api/v1/vitais?paciente=&limite=` | últimas amostras (mais recente primeiro) |
| GET | `/api/v1/vitais/<id>` | uma amostra |
| GET | `/api/v1/alertas?paciente=` | só amostras de nível alerta ou crítico |
| GET | `/api/v1/pacientes/<id>/resumo` | total, BPM médio e máximo, temperatura máxima, alertas |

Respostas: `201` gravada, `200` duplicada ignorada, `400` corpo não é JSON, `401` sem chave, `404` não encontrada, `422` amostra inválida.

## 🔧 Como executar

```bash
pip install -r requirements.txt
```

Copie `.env.exemplo` para `.env` e troque a chave (no Windows: `copy .env.exemplo .env`).

Em um terminal, suba a API:

```bash
python api.py
```

Em outro terminal, use o cliente:

```bash
python cliente.py simular
```

```bash
python cliente.py mqtt --duracao 120
```

```bash
python cliente.py consultar
```

- `simular` envia um roteiro que passa por todas as regras (inclusive amostra duplicada e inválida) e depois consulta.
- `mqtt` escuta o broker público da HiveMQ (ESP32 no Wokwi ou `src/simulador/simulador_esp32.py`) e repassa cada amostra para a API.
- `consultar` só faz os GETs.

Os e-mails ficam em `saida/emails/` como arquivos `.eml` (abrem no Outlook ou Thunderbird).

### Testes

```bash
python -m pytest -v
```

### Modo SMTP (servidor local de teste)

Suba um servidor SMTP local que só imprime as mensagens:

```bash
python -m aiosmtpd -n -l localhost:1025
```

No `.env`, mude para `EMAIL_MODO=smtp` e reinicie a API. Nenhuma senha é necessária, e nada sai da máquina.
