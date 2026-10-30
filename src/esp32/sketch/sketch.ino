/*
  CardioIA Fase 3: Monitoramento contínuo (wearable simulado)
  Aluno: Pedro Gustavo França Moreira (RM 568262)

  O que este firmware faz:
  1. Lê 3 sensores: DHT22 (temperatura e umidade), um botão que simula o
     batimento cardíaco (cada toque = 1 batimento) e um MPU6050 (movimento).
  2. Decide na própria placa (edge computing) se existe alerta: taquicardia,
     bradicardia, febre ou ausência de movimento. O LED vermelho acende mesmo
     sem internet, porque o paciente não pode depender da nuvem para ser avisado.
  3. Quando está online, publica cada amostra via MQTT. Quando está offline,
     guarda as amostras em duas filas circulares na RAM e, quando a conexão volta,
     envia tudo o que ficou pendente (alertas primeiro) e limpa as filas.

  A conectividade é simulada pela variável booleana wifiConectado, que depende de
  uma chave deslizante no circuito. Assim dá para ligar e desligar a "internet"
  durante a simulação e mostrar a resiliência funcionando.
*/

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <DHT.h>
#include <time.h>

// ---------------------------------------------------------------------------
// Credenciais
// O link do Wokwi é público, então nada de senha aqui. Se existir um arquivo
// segredos.h ao lado do sketch (ele fica fora do Git, ver segredos.exemplo.h),
// ele é usado. Se não existir, o firmware usa o broker público da HiveMQ, que
// não pede usuário nem senha e serve para a demonstração.
// ---------------------------------------------------------------------------
#if __has_include("segredos.h")
#include "segredos.h"
#else
#define WIFI_SSID "Wokwi-GUEST"        // rede virtual do Wokwi, sem senha
#define WIFI_SENHA ""
#define MQTT_HOST "broker.hivemq.com"  // broker público (sem TLS, sem login)
#define MQTT_PORTA 1883
#define MQTT_USUARIO ""
#define MQTT_SENHA ""
#define MQTT_TLS 0
#endif

// Tópicos MQTT. O prefixo com o RM evita misturar com dados de outras pessoas
// no broker público, que é compartilhado por todo mundo.
#define TOPICO_BASE "cardioia/rm568262/paciente01"
const char* TOPICO_VITAIS = TOPICO_BASE "/vitais";    // amostra ao vivo
const char* TOPICO_ALERTAS = TOPICO_BASE "/alertas";  // só amostras com alerta
const char* TOPICO_SYNC = TOPICO_BASE "/sync";        // pendentes do buffer offline
const char* TOPICO_STATUS = TOPICO_BASE "/status";    // online/offline (retido)
const char* ID_PACIENTE = "paciente01";

// ---------------------------------------------------------------------------
// Pinos
// ---------------------------------------------------------------------------
const int PINO_DHT = 15;
const int PINO_BOTAO_BPM = 4;     // botão para o GND, com pull-up interno
const int PINO_CHAVE_WIFI = 13;   // chave para o GND, com pull-up interno
const int PINO_LED_ONLINE = 26;   // verde: conectado ao broker
const int PINO_LED_ALERTA = 27;   // vermelho: alerta detectado na borda
const uint8_t MPU_ENDERECO = 0x68;

// ---------------------------------------------------------------------------
// Regras do negócio (todas em um lugar só para facilitar ajustes)
// ---------------------------------------------------------------------------
const uint32_t INTERVALO_AMOSTRA_MS = 5000;  // 1 amostra a cada 5 s = 720 por hora
const uint16_t CAP_NORMAIS = 2880;           // 2880 x 5 s = 4 horas offline
const uint16_t CAP_ALERTAS = 360;            // fila separada: 30 min de alerta contínuo
const uint32_t INTERVALO_SYNC_MS = 150;      // um pendente a cada 150 ms (2880 levam ~7 min)

const float LIMITE_FEBRE_C = 38.0;
const uint16_t LIMITE_TAQUI_BPM = 120;
const uint16_t LIMITE_BRADI_BPM = 50;
// Na vida real seria algo como 30 min parado. Na demonstração fica em 2 min
// para dar tempo de mostrar o alerta no vídeo.
const uint32_t LIMITE_SEM_MOV_S = 120;

const uint32_t BPM_EXPIRA_MS = 6000;   // sem toque por 6 s = sem leitura de pulso
const uint32_t DEBOUNCE_MS = 250;      // ignora toques a menos de 250 ms (máx. 240 bpm)
const float LIMIAR_MOVIMENTO_G = 0.08; // variação mínima entre leituras para contar como movimento

// Cada alerta é um bit. Assim uma amostra pode ter mais de um alerta ao mesmo
// tempo e ocupa só 1 byte na memória.
enum {
  AL_TAQUICARDIA = 1,
  AL_BRADICARDIA = 2,
  AL_FEBRE = 4,
  AL_SEM_MOVIMENTO = 8
};

// ---------------------------------------------------------------------------
// Estrutura de uma amostra
// Cada amostra ocupa 16 bytes. A temperatura é guardada como inteiro x10
// (36,7 °C vira 367), a umidade em % inteiro e o BPM em 1 byte (vai até 255).
// Com float em tudo seriam 20 bytes e a primeira versão, com 4000 amostras,
// não coube na DRAM do ESP32 (o linker recusou). Em vez do horário absoluto, guardo
// os segundos desde que a placa ligou: se ela ligou sem internet, ainda não
// sabe a hora certa. Na hora de enviar, o horário real é reconstruído.
// ---------------------------------------------------------------------------
struct Amostra {
  uint32_t seq;      // número sequencial, permite ao servidor detectar buracos e reordenar
  uint32_t up;       // segundos desde o boot no momento da leitura
  int16_t temp10;    // temperatura x10
  uint8_t umid;      // umidade relativa em % inteiro
  uint8_t bpm;       // 0 = sem leitura de pulso
  uint16_t semMovS;  // segundos sem movimento
  uint8_t alertas;   // bits de alerta
};

// ---------------------------------------------------------------------------
// Fila circular (buffer circular)
// Quando enche, a mais antiga é descartada para dar lugar à nova. Para um
// monitor cardíaco o dado mais recente vale mais que o antigo, e a placa
// nunca para de coletar por falta de espaço.
// ---------------------------------------------------------------------------
struct Fila {
  Amostra* itens;
  uint16_t cap;
  uint16_t inicio;
  uint16_t qtd;
  uint32_t descartadas;

  Fila(Amostra* buffer, uint16_t capacidade)
      : itens(buffer), cap(capacidade), inicio(0), qtd(0), descartadas(0) {}

  void inserir(const Amostra& a) {
    if (qtd == cap) {  // cheia: sobrescreve a mais antiga
      inicio = (inicio + 1) % cap;
      qtd--;
      descartadas++;
    }
    itens[(inicio + qtd) % cap] = a;
    qtd++;
  }
  bool vazia() const { return qtd == 0; }
  const Amostra& primeira() const { return itens[inicio]; }
  void removerPrimeira() {
    inicio = (inicio + 1) % cap;
    qtd--;
  }
};

// Os buffers ficam em memória estática para o tamanho ser conhecido na
// compilação (o PlatformIO mostra quanto de RAM sobra).
Amostra bufferNormais[CAP_NORMAIS];
Amostra bufferAlertas[CAP_ALERTAS];
Fila filaNormais(bufferNormais, CAP_NORMAIS);
Fila filaAlertas(bufferAlertas, CAP_ALERTAS);

// ---------------------------------------------------------------------------
// Objetos e estado global
// ---------------------------------------------------------------------------
DHT dht(PINO_DHT, DHT22);
#if MQTT_TLS
WiFiClientSecure clienteRede;  // TLS, porta 8883 (HiveMQ Cloud)
#else
WiFiClient clienteRede;        // TCP simples, porta 1883 (broker público)
#endif
PubSubClient mqtt(clienteRede);

bool wifiConectado = false;    // a variável booleana pedida no enunciado
bool estavaOnline = false;
bool ntpConfigurado = false;
uint32_t onlineDesdeMs = 0;    // quando a conexão voltou (para esperar o NTP)
uint32_t seqAtual = 0;
uint32_t ultimaAmostraMs = 0;
uint32_t ultimaTentativaMqttMs = 0;
uint32_t ultimaLeituraMpuMs = 0;
uint32_t ultimoMovimentoMs = 0;
uint8_t alertasAtuais = 0;
float ultimaTemp = 36.5, ultimaUmid = 50.0;
float axAnt = 0, ayAnt = 0, azAnt = 0;
bool mpuOk = false;
char clientId[32];

// Batimentos: a interrupção guarda o instante dos últimos 5 toques.
// O portMUX protege essas variáveis, porque o ESP32 tem 2 núcleos e a
// interrupção pode acontecer no meio de uma leitura.
const uint8_t JANELA_BATIDAS = 5;
volatile uint32_t instantesBatida[JANELA_BATIDAS];
volatile uint8_t qtdBatidas = 0;
volatile uint8_t idxBatida = 0;
volatile uint32_t ultimaBatidaMs = 0;
portMUX_TYPE muxBatidas = portMUX_INITIALIZER_UNLOCKED;

// ---------------------------------------------------------------------------
// Interrupção do botão: roda a cada toque. Fica curta de propósito (só anota
// o horário), porque código pesado dentro de interrupção trava o resto.
// ---------------------------------------------------------------------------
void IRAM_ATTR aoBater() {
  uint32_t agora = millis();
  portENTER_CRITICAL_ISR(&muxBatidas);
  uint32_t desdeUltima = agora - ultimaBatidaMs;
  if (desdeUltima >= DEBOUNCE_MS) {
    // Se ficou muito tempo sem tocar, começa uma janela nova. Senão os
    // toques antigos puxariam a média para baixo.
    if (desdeUltima > BPM_EXPIRA_MS) qtdBatidas = 0;
    instantesBatida[idxBatida] = agora;
    idxBatida = (idxBatida + 1) % JANELA_BATIDAS;
    if (qtdBatidas < JANELA_BATIDAS) qtdBatidas++;
    ultimaBatidaMs = agora;
  }
  portEXIT_CRITICAL_ISR(&muxBatidas);
}

// BPM = batimentos por minuto, calculado pela média dos intervalos entre os
// últimos toques (até 4 intervalos). Média de vários intervalos é mais estável
// que usar só o último.
uint16_t calcularBpm() {
  uint32_t copia[JANELA_BATIDAS];
  uint8_t n, idx;
  uint32_t ultima;
  portENTER_CRITICAL(&muxBatidas);
  for (uint8_t i = 0; i < JANELA_BATIDAS; i++) copia[i] = instantesBatida[i];
  n = qtdBatidas;
  idx = idxBatida;
  ultima = ultimaBatidaMs;
  portEXIT_CRITICAL(&muxBatidas);

  if (n < 2 || millis() - ultima > BPM_EXPIRA_MS) return 0;
  uint8_t idxNova = (idx + JANELA_BATIDAS - 1) % JANELA_BATIDAS;
  uint8_t idxAntiga = (n == JANELA_BATIDAS) ? idx : 0;
  uint32_t dt = copia[idxNova] - copia[idxAntiga];
  if (dt == 0) return 0;
  return (uint16_t)lroundf(60000.0f * (n - 1) / dt);
}

// ---------------------------------------------------------------------------
// MPU6050 lido direto pelo I2C (mesma técnica do capítulo de cloud), sem
// biblioteca extra. Retorna a aceleração em g nos 3 eixos.
// ---------------------------------------------------------------------------
bool lerAceleracao(float& ax, float& ay, float& az) {
  Wire.beginTransmission(MPU_ENDERECO);
  Wire.write(0x3B);  // registrador ACCEL_XOUT_H
  if (Wire.endTransmission(false) != 0) return false;
  if (Wire.requestFrom(MPU_ENDERECO, (uint8_t)6, (uint8_t)true) != 6) return false;
  int16_t rx = (Wire.read() << 8) | Wire.read();
  int16_t ry = (Wire.read() << 8) | Wire.read();
  int16_t rz = (Wire.read() << 8) | Wire.read();
  ax = rx / 16384.0f;  // escala padrão de +-2 g
  ay = ry / 16384.0f;
  az = rz / 16384.0f;
  return true;
}

// Movimento = mudança entre duas leituras seguidas. Comparar com a leitura
// anterior (e não com 1 g) faz o sensor parado e inclinado não contar como
// movimento, só a mudança conta.
void verificarMovimento() {
  if (!mpuOk || millis() - ultimaLeituraMpuMs < 200) return;
  ultimaLeituraMpuMs = millis();
  float ax, ay, az;
  if (!lerAceleracao(ax, ay, az)) return;
  float variacao = fabsf(ax - axAnt) + fabsf(ay - ayAnt) + fabsf(az - azAnt);
  if (variacao > LIMIAR_MOVIMENTO_G) ultimoMovimentoMs = millis();
  axAnt = ax;
  ayAnt = ay;
  azAnt = az;
}

// ---------------------------------------------------------------------------
// Regras de alerta. Roda na placa, então funciona com ou sem internet.
// ---------------------------------------------------------------------------
uint8_t avaliarAlertas(float temp, uint16_t bpm, uint32_t semMovS) {
  uint8_t a = 0;
  // bpm 0 significa que ninguém está apertando o botão (sem leitura), então
  // não é tratado como bradicardia para não gerar alarme falso.
  if (bpm > LIMITE_TAQUI_BPM) a |= AL_TAQUICARDIA;
  if (bpm > 0 && bpm < LIMITE_BRADI_BPM) a |= AL_BRADICARDIA;
  if (temp >= LIMITE_FEBRE_C) a |= AL_FEBRE;
  if (semMovS >= LIMITE_SEM_MOV_S) a |= AL_SEM_MOVIMENTO;
  return a;
}

void descreverAlertas(uint8_t a, char* saida, size_t tam) {
  saida[0] = '\0';
  if (a & AL_TAQUICARDIA) strlcat(saida, "taquicardia,", tam);
  if (a & AL_BRADICARDIA) strlcat(saida, "bradicardia,", tam);
  if (a & AL_FEBRE) strlcat(saida, "febre,", tam);
  if (a & AL_SEM_MOVIMENTO) strlcat(saida, "sem_movimento,", tam);
  size_t n = strlen(saida);
  if (n > 0) saida[n - 1] = '\0';  // tira a última vírgula
}

// Antes do NTP responder, o relógio do ESP32 marca 1970. Qualquer valor
// abaixo de nov/2023 significa "ainda não sei a hora".
bool relogioAcertado() { return time(nullptr) >= 1700000000; }

// Horário real da amostra: hora atual menos o tempo que passou desde a leitura.
// Retorna 0 se o relógio ainda não foi acertado pelo NTP.
uint32_t epochDaAmostra(const Amostra& a) {
  time_t agora = time(nullptr);
  if (!relogioAcertado()) return 0;
  uint32_t upAgora = millis() / 1000;
  return (uint32_t)agora - (upAgora - a.up);
}

// Monta o JSON da amostra. Uso snprintf em vez de ArduinoJson para não
// depender de mais uma biblioteca e não alocar memória dinâmica.
int montarJson(const Amostra& a, const char* origem, char* buf, size_t tam) {
  char motivos[64];
  descreverAlertas(a.alertas, motivos, sizeof(motivos));
  return snprintf(buf, tam,
                  "{\"id\":\"%s\",\"seq\":%lu,\"ts\":%lu,\"up\":%lu,"
                  "\"temp\":%.1f,\"umid\":%.1f,\"bpm\":%u,\"semMov\":%u,"
                  "\"alerta\":%s,\"motivos\":\"%s\",\"origem\":\"%s\"}",
                  ID_PACIENTE, (unsigned long)a.seq, (unsigned long)epochDaAmostra(a),
                  (unsigned long)a.up, a.temp10 / 10.0, (double)a.umid, a.bpm, a.semMovS,
                  a.alertas ? "true" : "false", motivos, origem);
}

// ---------------------------------------------------------------------------
// Conectividade
// ---------------------------------------------------------------------------
// Chave na posição da direita liga o pino ao GND (LOW) = "internet ligada".
bool chaveWifiLigada() { return digitalRead(PINO_CHAVE_WIFI) == LOW; }

// Não uso o while(!connected) do exemplo do capítulo: ele trava o loop
// enquanto tenta conectar, e travar o loop é parar de coletar sinais vitais.
// Aqui tenta uma vez a cada 5 s e volta para a coleta.
void tentarConectarMqtt() {
  if (millis() - ultimaTentativaMqttMs < 5000 && ultimaTentativaMqttMs != 0) return;
  ultimaTentativaMqttMs = millis();
  Serial.printf("[MQTT] Conectando em %s:%d ...\n", MQTT_HOST, MQTT_PORTA);
  // Last Will: se a placa sumir sem avisar, o próprio broker publica
  // "offline" no tópico de status. O dashboard fica sabendo da queda.
  bool ok;
  if (strlen(MQTT_USUARIO) > 0) {
    ok = mqtt.connect(clientId, MQTT_USUARIO, MQTT_SENHA, TOPICO_STATUS, 1, true, "offline");
  } else {
    ok = mqtt.connect(clientId, TOPICO_STATUS, 1, true, "offline");
  }
  if (ok) {
    mqtt.publish(TOPICO_STATUS, "online", true);
    Serial.println("[MQTT] Conectado.");
  } else {
    Serial.printf("[MQTT] Falhou (estado %d). Tento de novo em 5 s.\n", mqtt.state());
  }
}

void atualizarConectividade() {
  wifiConectado = chaveWifiLigada() && WiFi.status() == WL_CONNECTED;

  if (wifiConectado && !ntpConfigurado) {
    // Fuso de Brasília (UTC-3). O NTP acerta o relógio pela internet.
    configTime(-3 * 3600, 0, "pool.ntp.org", "time.google.com");
    ntpConfigurado = true;
  }

  if (wifiConectado) {
    if (!mqtt.connected()) tentarConectarMqtt();
  } else if (mqtt.connected()) {
    // Chave desligada: avisa que vai sair e desconecta, simulando a queda.
    mqtt.publish(TOPICO_STATUS, "offline", true);
    mqtt.disconnect();
  }

  bool online = wifiConectado && mqtt.connected();
  if (online != estavaOnline) {
    if (online) {
      onlineDesdeMs = millis();
      Serial.printf("[REDE] ONLINE. Pendentes: %u alertas + %u normais.\n", filaAlertas.qtd,
                    filaNormais.qtd);
    } else {
      Serial.println("[REDE] OFFLINE. As amostras passam a ser guardadas na memória local.");
    }
    estavaOnline = online;
  }
  digitalWrite(PINO_LED_ONLINE, online ? HIGH : LOW);
}

// ---------------------------------------------------------------------------
// Envio dos pendentes. Alertas saem primeiro porque são os que importam para
// a equipe médica. Cada amostra só sai da fila depois que o publish deu certo:
// se a conexão cair no meio, nada se perde.
// ---------------------------------------------------------------------------
void sincronizarPendentes() {
  if (!estavaOnline) return;
  // No primeiro teste no Wokwi, o buffer saiu antes do NTP responder e as
  // amostras guardadas chegaram com ts = 0. Agora o envio espera o relógio
  // por até 15 s. Se o NTP não responder, envia assim mesmo: o campo "up"
  // ainda permite ordenar, e não vale segurar alertas por causa da hora.
  if (!relogioAcertado() && millis() - onlineDesdeMs < 15000) return;

  // Uma amostra por vez, com intervalo. No segundo teste no Wokwi a placa
  // mandava até 10 seguidas e, de cada rajada, só uma chegava ao Node-RED
  // (o publish com QoS 0 retorna "ok" sem confirmação do broker). Espaçando,
  // o mqtt.loop() roda entre um envio e outro e a pilha de rede respira.
  static uint32_t ultimoEnvioSyncMs = 0;
  if (millis() - ultimoEnvioSyncMs < INTERVALO_SYNC_MS) return;

  Fila* fila = !filaAlertas.vazia() ? &filaAlertas : (!filaNormais.vazia() ? &filaNormais : nullptr);
  if (fila == nullptr) return;
  char json[320];
  montarJson(fila->primeira(), "buffer", json, sizeof(json));
  ultimoEnvioSyncMs = millis();
  if (!mqtt.publish(TOPICO_SYNC, json)) return;  // falhou: tenta de novo na próxima vez
  Serial.print("[SYNC] ");
  Serial.println(json);
  fila->removerPrimeira();
  if (filaAlertas.vazia() && filaNormais.vazia()) {
    Serial.println("[SYNC] Memória local limpa. Tudo sincronizado.");
  }
}

// ---------------------------------------------------------------------------
// Uma leitura completa: lê sensores, avalia alertas e envia ou guarda.
// ---------------------------------------------------------------------------
void coletarAmostra() {
  float t = dht.readTemperature();
  float h = dht.readHumidity();
  if (isnan(t) || isnan(h)) {
    // Falha pontual de leitura: repete o último valor válido em vez de
    // mandar lixo para a nuvem.
    Serial.println("[DHT] Falha na leitura, usando o último valor válido.");
  } else {
    ultimaTemp = t;
    ultimaUmid = h;
  }

  uint16_t bpm = calcularBpm();
  uint32_t semMovS = (millis() - ultimoMovimentoMs) / 1000;

  Amostra a;
  a.seq = ++seqAtual;
  a.up = millis() / 1000;
  a.temp10 = (int16_t)lroundf(ultimaTemp * 10);
  a.umid = (uint8_t)constrain(lroundf(ultimaUmid), 0, 100);
  a.bpm = bpm > 255 ? 255 : bpm;
  a.semMovS = semMovS > 65535 ? 65535 : semMovS;
  a.alertas = avaliarAlertas(ultimaTemp, bpm, semMovS);

  alertasAtuais = a.alertas;
  digitalWrite(PINO_LED_ALERTA, alertasAtuais ? HIGH : LOW);

  char json[320];
  montarJson(a, "live", json, sizeof(json));

  bool enviado = false;
  if (estavaOnline) {
    enviado = mqtt.publish(TOPICO_VITAIS, json);
    if (enviado && a.alertas) mqtt.publish(TOPICO_ALERTAS, json);
  }

  if (enviado) {
    Serial.print("[LIVE] ");
    Serial.println(json);
  } else {
    // Sem conexão (ou o envio falhou): guarda para mandar depois.
    if (a.alertas) {
      filaAlertas.inserir(a);
    } else {
      filaNormais.inserir(a);
    }
    Serial.printf("[OFFLINE] #%lu guardada | T=%.1f U=%.1f BPM=%u semMov=%us alerta=%u | "
                  "fila normais %u/%u, alertas %u/%u, descartadas %lu\n",
                  (unsigned long)a.seq, ultimaTemp, ultimaUmid, bpm, a.semMovS, a.alertas,
                  filaNormais.qtd, CAP_NORMAIS, filaAlertas.qtd, CAP_ALERTAS,
                  (unsigned long)(filaNormais.descartadas + filaAlertas.descartadas));
  }
}

void setup() {
  Serial.begin(115200);
  delay(200);
  Serial.println();
  Serial.println("=== CardioIA Fase 3 | monitor vestível simulado ===");
  Serial.printf("Amostra a cada %lu s | fila normais %u (%.1f h) | fila alertas %u | %u bytes por amostra\n",
                (unsigned long)(INTERVALO_AMOSTRA_MS / 1000), CAP_NORMAIS,
                CAP_NORMAIS * (INTERVALO_AMOSTRA_MS / 1000.0) / 3600.0, CAP_ALERTAS,
                (unsigned)sizeof(Amostra));

  pinMode(PINO_BOTAO_BPM, INPUT_PULLUP);
  pinMode(PINO_CHAVE_WIFI, INPUT_PULLUP);
  pinMode(PINO_LED_ONLINE, OUTPUT);
  pinMode(PINO_LED_ALERTA, OUTPUT);
  attachInterrupt(digitalPinToInterrupt(PINO_BOTAO_BPM), aoBater, FALLING);

  dht.begin();

  Wire.begin(21, 22);
  Wire.beginTransmission(MPU_ENDERECO);
  Wire.write(0x6B);  // PWR_MGMT_1: tira o MPU6050 do modo de suspensão
  Wire.write(0);
  mpuOk = (Wire.endTransmission(true) == 0);
  Serial.println(mpuOk ? "[MPU] MPU6050 ok." : "[MPU] MPU6050 não respondeu.");
  if (mpuOk) lerAceleracao(axAnt, ayAnt, azAnt);
  ultimoMovimentoMs = millis();

  // ID único por placa + número aleatório, para duas simulações abertas
  // ao mesmo tempo não derrubarem uma à outra no broker.
  snprintf(clientId, sizeof(clientId), "cardioia-%06lx", (unsigned long)(esp_random() & 0xFFFFFF));

#if MQTT_TLS
  // Sem verificação de certificado, igual ao exemplo do capítulo 8. O canal
  // fica cifrado, mas não confirma a identidade do servidor. Em produção o
  // certificado da CA deveria ser carregado com setCACert().
  clienteRede.setInsecure();
#endif
  mqtt.setServer(MQTT_HOST, MQTT_PORTA);
  mqtt.setBufferSize(512);   // o padrão de 256 bytes é curto para o JSON
  mqtt.setSocketTimeout(3);  // não fica preso muito tempo se o broker não responder
  mqtt.setKeepAlive(15);

  // O rádio Wi-Fi conecta em segundo plano. Quem decide se está "online" é a chave.
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_SENHA);
  Serial.printf("[REDE] Wi-Fi iniciando (%s). Chave %s.\n", WIFI_SSID,
                chaveWifiLigada() ? "LIGADA" : "DESLIGADA");
}

void loop() {
  atualizarConectividade();
  if (mqtt.connected()) mqtt.loop();
  verificarMovimento();

  if (millis() - ultimaAmostraMs >= INTERVALO_AMOSTRA_MS) {
    ultimaAmostraMs = millis();
    coletarAmostra();
  }

  sincronizarPendentes();
  delay(10);
}
