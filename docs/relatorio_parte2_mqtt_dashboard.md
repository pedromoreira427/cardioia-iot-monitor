# Relatório Parte 2: transmissão MQTT e dashboard (Fog/Cloud Computing)

**CardioIA Fase 3 | Pedro Gustavo França Moreira (RM 568262)**

## 1. Arquitetura

```
ESP32 (borda)  --MQTT-->  Broker HiveMQ  --MQTT-->  Node-RED (névoa)  -->  Dashboard /ui
  lê sensores              (nuvem)                    confere limites        painel do paciente,
  decide alerta                                       classifica o nível     gráficos de tendência,
  guarda offline                                      junta o estado         histórico de alertas
```

Cada camada faz o que os capítulos 8 e 9 recomendam para ela:

- **Borda (ESP32):** coleta, decide o alerta na hora e guarda os dados quando a rede cai. É a camada de latência mais baixa e a única que funciona sem conexão.
- **Nuvem (broker MQTT):** só transporta. O ESP32 e o Node-RED não precisam saber o endereço um do outro, os dois só falam com o broker.
- **Névoa (Node-RED na máquina local):** recebe de um ou vários dispositivos, confere de novo os limites, agrega e mostra. Num hospital seria o gateway do andar, juntando dados de vários pacientes antes de mandar para a nuvem.

## 2. Por que MQTT

MQTT é um protocolo de publicação e assinatura (*publish/subscribe*) feito para dispositivos pequenos: o cabeçalho tem poucos bytes, a conexão TCP fica aberta (não é preciso abrir uma por mensagem como em HTTP) e o broker cuida de entregar a quem assinou. Para um wearable que manda uma amostra a cada 5 s, isso significa menos bateria gasta no rádio, que é o componente que mais consome energia num dispositivo IoT (capítulo 9, seção 4.2).

## 3. Tópicos

Todos começam com `cardioia/rm568262/paciente01`. O RM no meio do caminho existe porque o broker público é compartilhado por qualquer pessoa: sem um prefixo único, outro aluno publicando em `cardioia/paciente01` misturaria dados com os meus. A hierarquia `projeto/dono/paciente/tipo` também permite assinar tudo de um paciente com `cardioia/rm568262/paciente01/#` ou só os alertas de todos com `cardioia/rm568262/+/alertas`.

| Tópico | Quem publica | Quando | Retido |
|---|---|---|---|
| `.../vitais` | ESP32 | a cada amostra, se online | não |
| `.../alertas` | ESP32 | junto com a amostra, só se tiver alerta | não |
| `.../sync` | ESP32 | amostras que estavam guardadas, quando a conexão volta | não |
| `.../status` | ESP32 e o próprio broker | `online` ao conectar; `offline` ao desligar a chave ou pelo Last Will | sim |

**Last Will (testamento).** Ao conectar, o ESP32 deixa registrado no broker: "se eu sumir sem avisar, publique `offline` em `.../status`". Se a placa perder energia ou a rede cair de verdade, quem avisa o dashboard é o broker. Como a mensagem é retida, quem abrir o painel depois já vê o último estado, sem esperar a próxima publicação.

**Separação entre `vitais` e `sync`.** As amostras atrasadas não entram no tópico ao vivo. Se entrassem, o gráfico em tempo real as desenharia com a hora da chegada, criando um pico falso de dados. No `sync` elas chegam com o horário original da leitura (campo `ts`) e podem ser gravadas no histórico na posição certa (é o que a API do Ir Além 1 faz).

## 4. Formato do payload (JSON)

```json
{"id":"paciente01","seq":123,"ts":1792780578,"up":615,"temp":36.7,"umid":55.0,
 "bpm":78,"semMov":12,"alerta":false,"motivos":"","origem":"live"}
```

| Campo | Tipo | Significado |
|---|---|---|
| `id` | texto | identificador do paciente |
| `seq` | inteiro | número sequencial da amostra; o servidor detecta buracos e duplicatas por ele |
| `ts` | inteiro | horário da leitura em segundos Unix (0 se o relógio ainda não foi acertado pelo NTP) |
| `up` | inteiro | segundos desde que a placa ligou |
| `temp` | decimal | temperatura em °C (1 casa) |
| `umid` | decimal | umidade relativa em % |
| `bpm` | inteiro | batimentos por minuto; 0 = sem leitura de pulso |
| `semMov` | inteiro | segundos desde o último movimento detectado |
| `alerta` | booleano | a placa detectou algum alerta |
| `motivos` | texto | lista separada por vírgula: `taquicardia`, `bradicardia`, `febre`, `sem_movimento` |
| `origem` | texto | `live` (ao vivo) ou `buffer` (veio da memória offline) |

O JSON é montado com `snprintf`, sem biblioteca extra e sem alocação dinâmica. A mensagem tem por volta de 200 bytes, por isso o buffer do PubSubClient foi aumentado de 256 para 512 bytes (`mqtt.setBufferSize(512)`).

## 5. Conexão, reconexão e QoS

- A reconexão **não trava o loop**. O exemplo do capítulo usa `while (!client.connected())`, que para tudo até conectar. Aqui o firmware tenta uma vez a cada 5 s e volta para a coleta; parar de coletar sinais vitais por causa da rede seria justamente o que a resiliência quer evitar.
- O `clientId` tem um número aleatório (`cardioia-xxxxxx`). Dois clientes com o mesmo ID derrubam um ao outro no broker.
- **QoS.** A biblioteca PubSubClient só publica com QoS 0 (entrega no máximo uma vez, sem confirmação do broker). O Node-RED assina com QoS 1, mas a entrega efetiva é sempre o menor dos dois, ou seja, 0. Na prática, o `publish()` retornar verdadeiro significa que a mensagem foi escrita na conexão TCP, não que o broker confirmou. Se a conexão cair exatamente nesse instante, uma amostra pode se perder. Compensações que já existem: o campo `seq` deixa o servidor perceber o buraco, e a API ignora duplicatas. A melhoria para um produto real seria trocar por uma biblioteca com QoS 1 (por exemplo a `esp-mqtt` da Espressif) e só tirar a amostra da fila depois do PUBACK.

## 6. Broker: público na demonstração, HiveMQ Cloud como opção segura

| | Broker público `broker.hivemq.com:1883` | HiveMQ Cloud `...s1.eu.hivemq.cloud:8883` |
|---|---|---|
| Autenticação | nenhuma | usuário e senha por dispositivo |
| Criptografia | nenhuma (texto puro) | TLS |
| Quem vê os dados | qualquer um que assine o tópico | só quem tem credencial |
| Uso aqui | demonstração no Wokwi e no vídeo | modo pronto no firmware (`MQTT_TLS 1`) |

A demonstração usa o broker público por um motivo de segurança, não de preguiça: **o projeto do Wokwi é aberto para qualquer um que tenha o link**, e o link vai para a correção. Uma senha do HiveMQ Cloud colada no sketch estaria exposta. Os dados da demonstração são simulados, então o broker público não expõe ninguém.

Para usar o HiveMQ Cloud, basta criar `src/esp32/sketch/segredos.h` a partir de `segredos.exemplo.h`. O sketch detecta o arquivo com `__has_include` e passa a usar `WiFiClientSecure` na porta 8883. Esse arquivo está no `.gitignore`. Os dois modos foram compilados com o PlatformIO: o modo TLS ocupa 98.968 bytes de RAM e 923.153 bytes de flash, contra 97.956 e 788.345 no modo público; a biblioteca de TLS custa cerca de 135 KB de flash. O TLS foi configurado com `setInsecure()`, como no exemplo do capítulo 8: o canal fica cifrado, mas a placa não confere o certificado do servidor. Em produção o certificado da autoridade certificadora deve ser carregado com `setCACert()`.

Com dados reais de pacientes o broker público seria inaceitável: dados de saúde são dados pessoais sensíveis pela LGPD e precisam de controle de acesso e criptografia no transporte.

## 7. Configuração do dashboard no Node-RED

O fluxo está em `src/node-red/flows.json` (gerado por `gerar_flows.py`, que deixa as regras legíveis e versionadas). Usei o pacote clássico `node-red-dashboard`, mais leve que o Dashboard 2.0, porque minha máquina tem pouca memória. O painel é um nó `ui_template` com HTML e CSS próprios, então não é preciso instalar mais nenhum pacote.

**Referência visual.** Segui o jeito dos monitores de beira de leito: fundo escuro, um número grande por sinal vital e a prioridade do alarme indicada pela cor. Pela IEC 60601-1-8 (norma de alarmes de equipamento médico), vermelho fica para a prioridade alta e amarelo para a média. Usei amarelo para atenção, laranja para alerta e vermelho para crítico. A cor nunca aparece sozinha: cada estado tem ícone e texto, para quem é daltônico também entender. A frequência cardíaca é o número de destaque, maior que os outros, porque é o sinal principal de um monitor cardíaco. A cor de cada série (FC em azul, temperatura em laranja) é a mesma no cartão e no gráfico, para o olho ligar um ao outro.

**Nós de entrada (`mqtt in`):** três assinaturas, todas no mesmo broker:
- `.../vitais` como JSON;
- `.../status` como texto (online/offline, inclusive o Last Will);
- `.../sync` como JSON (amostras que estavam guardadas na placa).

**Função "Avaliar vitais (regras fog)":** confere de novo os limites e classifica cada sinal em normal, atenção ou alerta, com os mesmos limites do Ir Além 1: FC acima de 100 é atenção, acima de 120 ou abaixo de 50 é alerta; temperatura a partir de 37,5 °C é atenção (estado febril) e a partir de 38 °C, alerta (febre); 120 s parado é alerta. O nível geral é o pior dos três, e vira **crítico** nas combinações perigosas (febre com taquicardia, ou paciente parado com FC anormal). Os mesmos limites estão no firmware, mas conferir de novo na névoa tem dois motivos: se um dispositivo estiver com firmware antigo, o painel continua coerente; e mudar um limite no Node-RED vale para todos os pacientes na hora, sem regravar placa nenhuma. Se a placa mandar `alerta: true` e a névoa não achar motivo, o painel respeita a placa. Amostras com `bpm = 0` (ninguém apertando o botão) aparecem como "sem leitura" e não entram no gráfico, para não desenhar quedas falsas até zero.

**Função "Montar painel":** junta as três entradas num estado só, guardado no contexto do nó. Assim, ao recarregar a página, o painel volta completo. Uma amostra ao vivo chegando também marca o dispositivo como online, mesmo que o último status retido no broker seja um `offline` antigo.

**O que aparece na tela:**

| Área | Conteúdo |
|---|---|
| Cabeçalho | paciente, status do dispositivo (online ou "offline, guardando na placa"), número e hora da última amostra |
| Faixa de alarme | nível geral com ícone e motivos; pisca em alerta e crítico (não pisca se o sistema pedir menos movimento) |
| Cartões | frequência cardíaca (destaque), temperatura, tempo parado e umidade, cada um com valor, faixa de referência e estado |
| Buffer offline | quantas amostras chegaram pelo `sync` e o horário original da última |
| Histórico de alertas | últimos 6 alertas, com hora; os que vieram do buffer têm a etiqueta "offline". Só entra uma linha nova quando o tipo de problema muda, senão a mesma febre entraria a cada 5 s |
| Medidores (gauge) | frequência cardíaca (40 a 180 bpm) e temperatura (34 a 41 °C), verde no normal, amarelo na atenção (FC acima de 100, temperatura a partir de 37,5) e vermelho no alerta (FC acima de 120, temperatura a partir de 38). A FC só atualiza quando há leitura, para o ponteiro não cair a zero |
| Tendência | gráficos de FC (40 a 180 bpm) e temperatura (34 a 41 °C) dos últimos 5 minutos, um gráfico por grandeza (escalas diferentes não dividem eixo) |

## 8. Testes realizados

O dashboard foi testado nesta máquina com o Node-RED 4.1.17 e o `node-red-dashboard` 3.6.6, conectado ao broker público. Para gerar os dados usei `src/simulador/simulador_esp32.py`, que publica o mesmo JSON e os mesmos tópicos do firmware, com um roteiro de 20 amostras: normal, taquicardia, febre offline, normal offline e volta da conexão. O log está em `data/log_simulador_demo.txt` e os prints em `docs/img/`:

- `teste_simulador_1_normal.jpg`: LED verde, medidores no verde, dispositivo ONLINE;
- `teste_simulador_2_alerta.jpg`: taquicardia de 131 bpm, LED vermelho;
- `teste_simulador_3_offline.jpg`: dispositivo OFFLINE, gráfico parado;
- `teste_simulador_4_sync.jpg`: conexão de volta, "6 recebidas" no buffer offline.

No teste de volta da conexão, as 3 amostras de febre guardadas chegaram antes das 3 normais, confirmando a prioridade dos alertas.

Esses quatro prints são da primeira versão do painel (medidores tipo gauge e LED). Depois redesenhei o painel no formato da seção 7 e testei de novo com o mesmo simulador: os níveis, o histórico (inclusive as febres vindas do buffer com a etiqueta offline) e o contador de sincronizadas funcionaram.

Os prints com o ESP32 rodando no Wokwi ao lado do painel novo ficam em `docs/img/wokwi_*.png` (normal, taquicardia de 164 bpm e sync com febre). Nessa rodada o painel ainda não tinha os medidores: ao conferir o enunciado, vi que tinha tirado os gauges no redesenho e os coloquei de volta. Os prints `docs/img/dashboard_medidores_normal.png` e `dashboard_medidores_alerta.png` mostram o painel final com os medidores, alimentado pelo simulador (na taquicardia de 134 bpm o medidor de FC fica vermelho).

## 9. Limitações

- QoS 0 na publicação (seção 5).
- O Node-RED fica na máquina local: se ela desligar, o painel some, embora o ESP32 continue coletando e o broker continue no ar. Em produção o Node-RED rodaria num servidor ou gateway dedicado.
- O dashboard mostra um paciente. Para vários, bastaria trocar `paciente01` por `+` na assinatura e separar por `id` na função.
- Não há histórico persistente no Node-RED. O histórico fica com a API do Ir Além 1 (SQLite) ou, numa versão de nuvem, com InfluxDB e Grafana Cloud, como no capítulo 8. O Grafana é opcional no enunciado e não foi feito.
