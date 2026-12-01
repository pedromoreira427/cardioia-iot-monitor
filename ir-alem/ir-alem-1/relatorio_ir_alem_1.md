# Relatório Ir Além 1: comunicação automatizada com REST e e-mail

**CardioIA Fase 3 | Pedro Gustavo França Moreira (RM 568262)**

## 1. O que foi feito

Um pequeno sistema de automação (RPA) em Python que recebe os sinais vitais, decide o risco e avisa a equipe por e-mail, sem ninguém precisar olhar o painel o tempo todo.

```
ESP32 / simulador --MQTT--> cliente.py (ponte) --POST--> api.py --> risco.py --> notificador.py --> e-mail (.eml ou SMTP)
                                                  <--GET--- consultas            SQLite
```

| Arquivo | Papel |
|---|---|
| `api.py` | API REST em Flask: recebe, valida, avalia, grava no SQLite e dispara o e-mail |
| `risco.py` | regras de risco (taquicardia, bradicardia, febre, ausência de movimento e combinações) |
| `notificador.py` | monta o e-mail com `email.message` e grava `.eml` ou envia por `smtplib` |
| `cliente.py` | cliente REST com `requests`: envia (POST) e consome (GET); também faz a ponte MQTT para REST |
| `tests/` | 36 testes automáticos com pytest |

Escolhi **Flask** em vez de FastAPI porque instala menos dependências e pesa menos na minha máquina. O banco é **SQLite**: um arquivo só, sem servidor.

## 2. API REST

| Método e rota | O que faz | Códigos de resposta |
|---|---|---|
| `GET /api/v1/saude` | verifica se a API está no ar (sem chave) | 200 |
| `POST /api/v1/vitais` | recebe uma amostra no formato do ESP32 | 201 criada, 200 duplicada, 400 não é JSON, 401 sem chave, 422 inválida |
| `GET /api/v1/vitais?paciente=&limite=` | últimas amostras, mais recente primeiro | 200, 401 |
| `GET /api/v1/vitais/<id>` | uma amostra | 200, 404 |
| `GET /api/v1/alertas?paciente=` | só nível alerta ou crítico | 200 |
| `GET /api/v1/pacientes/<id>/resumo` | total, BPM médio e máximo, temperatura máxima, quantidade de alertas | 200, 404 |

Decisões importantes:

- **Autenticação por chave** no cabeçalho `X-API-Key`. O valor vem da variável de ambiente `CARDIOIA_API_KEY` (arquivo `.env`, fora do Git). O capítulo 2 mostra JWT; para comunicação entre máquinas uma chave fixa por serviço é suficiente e mais simples. Com usuários humanos, JWT seria o caminho.
- **Validação antes de tudo.** Campos obrigatórios, tipos (o booleano `true` não passa como número) e faixas fisicamente possíveis: BPM de 0 a 250 e temperatura de 25 a 45 °C. Um 52 °C é defeito de sensor, não paciente, e volta como 422 com o motivo.
- **Duplicatas ignoradas.** Se a conexão cair no meio do `sync`, o ESP32 reenvia amostras. A restrição `UNIQUE (paciente, seq, up)` no banco faz a API responder 200 "duplicada ignorada" em vez de gravar duas vezes.
- **Grava primeiro, avisa depois.** Se o servidor de e-mail estiver fora do ar, a amostra já está salva e a resposta informa a falha do envio.

## 3. Lógica de risco

| Regra | Limite | Nível | Justificativa |
|---|---|---|---|
| Frequência elevada | 101 a 120 bpm | atenção | acima de 100 bpm já é taquicardia pela definição clínica, mas andar pela casa passa disso |
| Taquicardia | mais de 120 bpm | alerta | valor do enunciado; reduz alarmes falsos por esforço leve |
| Bradicardia | menos de 50 bpm (e mais de 0) | alerta | 60 bpm daria alarme falso em quem faz atividade física |
| Sem leitura de pulso | 0 bpm | atenção | no simulador é "ninguém apertando o botão"; num sensor real, falha de contato |
| Estado febril | 37,5 a 37,9 °C | atenção | temperatura axilar subindo |
| Febre | 38,0 °C ou mais | alerta | valor do enunciado |
| Febre alta | 39,5 °C ou mais | alerta | registrado no motivo do e-mail |
| Ausência de movimento | 120 s parado | alerta | demonstração; em produção seria cerca de 30 min durante o dia |
| Febre + taquicardia | as duas juntas | **crítico** | combinação usada em triagem de infecção grave (sepse) |
| Parado + frequência anormal | as duas juntas | **crítico** | pode ser desmaio ou queda |

O nível só sobe, nunca desce: a amostra fica com o pior nível entre as regras que dispararam, e todos os motivos vão para o e-mail. Regras explícitas foram escolhidas de propósito: quem recebe o alerta precisa entender por que ele foi disparado.

## 4. Disparo do e-mail

Apenas os níveis **alerta** e **crítico** geram e-mail. O e-mail é montado com `EmailMessage` (assunto com nível e motivos, corpo com os sinais vitais e os motivos, e `X-Priority: 1` no nível crítico). Dois modos, escolhidos pela variável `EMAIL_MODO`:

- `arquivo` (padrão): grava o e-mail completo como `.eml` em `saida/emails/`. Abre no Outlook ou Thunderbird. Exemplos reais da execução em `logs/exemplos_email/`.
- `smtp`: envia com `smtplib` para um servidor de teste local (`python -m aiosmtpd -n -l localhost:1025`). Nada sai para a internet.

**Não há senha no código.** Se um dia for usado com servidor real, usuário e senha vêm do `.env`.

**Cooldown contra spam.** Uma taquicardia de 10 minutos geraria 120 e-mails iguais. O notificador guarda o último envio por paciente e por **conjunto de problemas**: o mesmo conjunto só manda e-mail de novo depois de 10 min (`EMAIL_COOLDOWN_S`). Na primeira versão a chave do cooldown era o nível; o teste com o cliente mostrou que uma febre logo depois de uma taquicardia não gerava e-mail, porque as duas eram "alerta". Corrigi para usar os códigos das regras e criei um teste para isso (`test_problema_novo_avisa_mesmo_no_cooldown`).

## 5. Testes e execução

**Testes automáticos** (`python -m pytest -v`, log completo em `logs/pytest.log`):

```
collected 36 items
tests/test_api.py ........... (10 testes: 401, 201, 200 duplicada, 400, 422, consultas, e-mail, cooldown, prioridade)
tests/test_email_smtp.py .    (envio SMTP real para um servidor aiosmtpd local)
tests/test_risco.py ......... (25 testes: cada limite, os casos de borda 100/120/50/119/120 s e a validação)
============================= 36 passed in 1.33s ==============================
```

**Cliente contra a API rodando** (`python cliente.py simular`, log em `logs/cliente_simular.log`), resumo das 10 amostras do roteiro:

```
[1]  normal                       201  normal   sem e-mail
[3]  frequência elevada (108)     201  atencao  sem e-mail
[4]  taquicardia (134)            201  alerta   e-mail ENVIADO
[5]  taquicardia repetida (138)   201  alerta   sem e-mail (cooldown de 600 s)
[6]  febre (38,4)                 201  alerta   e-mail ENVIADO
[7]  febre + taquicardia          201  critico  e-mail ENVIADO
[8]  parado 150 s                 201  alerta   e-mail ENVIADO
[9]  parado + bradicardia (44)    201  critico  e-mail ENVIADO
[10] sem leitura de pulso         201  atencao  sem e-mail
reenvio da última amostra         200  duplicada ignorada
temperatura 52 °C                 422  temp fora da faixa possível (25 a 45 °C)
GET /pacientes/paciente01/resumo: total 10, alertas 6, críticos 2, bpm_max 138, temp_max 38.6
```

**Ponte MQTT para REST** (`python cliente.py mqtt`, log em `logs/cliente_mqtt.log`): com o simulador publicando febre no broker público, as 5 amostras recebidas viraram POST na API (status 201, nível alerta). Nenhuma gerou e-mail porque a febre já tinha sido avisada menos de 10 min antes, que é o comportamento esperado do cooldown.

## 6. Limitações

- O cooldown fica em memória: se a API reiniciar, ele zera.
- SQLite atende um servidor só. Com vários pacientes e servidores seria um banco como PostgreSQL ou um banco de séries temporais.
- A ponte MQTT para REST roda como um script; em produção seria um serviço que reinicia sozinho, ou o próprio Node-RED fazendo o POST.
- Os limites são fixos e iguais para todos. Na prática, o médico ajustaria por paciente (um atleta tem frequência de repouso mais baixa, por exemplo).
