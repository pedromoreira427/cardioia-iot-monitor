# Relatório Parte 1: armazenamento e processamento local (Edge Computing)

**CardioIA Fase 3 | Pedro Gustavo França Moreira (RM 568262)**

## 1. O que foi montado

Um wearable cardíaco simulado no Wokwi com ESP32 DevKit C v4 e três sensores:

| Sensor | Pino | O que representa |
|---|---|---|
| DHT22 | GPIO 15 | temperatura corporal e umidade (conta como 1 sensor) |
| Botão (tecla B do teclado) | GPIO 4, com pull-up interno | cada toque é um batimento; o firmware calcula o BPM |
| MPU6050 (I2C) | SDA 21, SCL 22 | movimento do paciente, usado no alerta de ausência de movimento |

Também há uma chave deslizante (GPIO 13) que simula a internet, um LED verde (GPIO 26) aceso quando a placa está conectada ao broker e um LED vermelho (GPIO 27) aceso quando há alerta.

Arquivos: `src/esp32/sketch/sketch.ino` (código comentado), `src/esp32/diagram.json` (circuito) e `src/esp32/libraries.txt` (bibliotecas do Wokwi).

## 2. Fluxo de funcionamento

O `loop()` nunca fica parado esperando rede. A cada volta ele faz quatro coisas:

1. **Confere a conectividade.** A variável booleana `wifiConectado` é verdadeira só quando a chave está ligada e o rádio Wi-Fi está associado. Se a chave desliga, a placa avisa o broker ("offline") e desconecta, simulando a queda.
2. **Confere o movimento** a cada 200 ms. Movimento é a variação de aceleração entre duas leituras seguidas maior que 0,08 g. Comparar com a leitura anterior (e não com 1 g) evita que o sensor parado e inclinado conte como movimento.
3. **A cada 5 segundos coleta uma amostra:** lê o DHT22, calcula o BPM e o tempo sem movimento, e avalia os alertas na própria placa:
   - taquicardia: mais de 120 bpm;
   - bradicardia: menos de 50 bpm (0 bpm significa "ninguém tocando o botão" e não gera alarme);
   - febre: 38,0 °C ou mais;
   - ausência de movimento: 120 s parado (na demonstração; num produto real seria algo como 30 min).
   O LED vermelho acende na hora, com ou sem internet. Esse é o ponto do edge computing: a decisão crítica não depende da nuvem.
4. **Envia ou guarda.** Se está online, publica a amostra via MQTT (Parte 2) e imprime `[LIVE]` no Monitor Serial. Se está offline, guarda na memória local e imprime `[OFFLINE]` com a ocupação das filas.

**Cálculo do BPM.** O toque no botão dispara uma interrupção (`aoBater`) que só anota o horário, porque código pesado dentro de interrupção trava o resto. O BPM é a média dos intervalos entre os últimos 5 toques: `60000 x (n - 1) / (tempo do último - tempo do primeiro)`. Toques a menos de 250 ms são ignorados (debounce, limite de 240 bpm). Se passar 6 s sem toque, o BPM vira 0 e a janela recomeça, para toques antigos não puxarem a média para baixo.

## 3. Lógica de resiliência offline

Pela limitação do simulador (o SPIFFS do Wokwi é volátil, conforme o enunciado), as amostras ficam em **duas filas circulares na RAM**, e o Monitor Serial é o registro de tudo o que aconteceu.

- **Fila de normais:** 2.880 amostras.
- **Fila de alertas:** 360 amostras, separada. Uma madrugada inteira de amostras normais nunca empurra um alerta para fora.

Quando a conexão volta, a função `sincronizarPendentes()` envia primeiro todos os alertas e depois as normais, em ordem cronológica, no tópico `.../sync`, e imprime cada uma com `[SYNC]`. Ela envia no máximo 10 por volta do `loop()`, para a coleta continuar no meio da sincronização. **Cada amostra só sai da fila depois que o `publish()` retornou sucesso**: se a conexão cair no meio, o resto continua guardado. Quando as filas esvaziam, aparece `[SYNC] Memória local limpa. Tudo sincronizado.` (o equivalente a "apagar o arquivo local" do enunciado).

**Horário das amostras guardadas.** A placa pode ligar sem internet e sem saber a hora. Por isso cada amostra guarda só os segundos desde o boot. Na hora de enviar, o horário real é reconstruído: `hora atual (NTP) - (segundos agora - segundos da amostra)`. Assim o servidor recebe a hora certa da leitura, e não a hora em que ela chegou.

## 4. Limite de armazenamento e justificativa

| Item | Valor |
|---|---|
| Intervalo entre amostras | 5 s (720 por hora) |
| Tamanho de uma amostra | 16 bytes |
| Fila de normais | 2.880 amostras = **4 horas offline** |
| Fila de alertas | 360 amostras = 30 min de alerta contínuo |
| Memória das filas | (2.880 + 360) x 16 = 51.840 bytes |
| RAM usada pelo firmware inteiro (PlatformIO) | 97.956 de 327.680 bytes (29,9%) |

**Por que 5 s?** Temperatura corporal muda devagar e a frequência cardíaca média de 5 s é suficiente para triagem. Amostrar mais rápido encheria a memória sem ganho clínico; o alerta é calculado na placa de qualquer jeito.

**Por que 4 horas?** O cenário de negócio é um paciente monitorado em casa. As quedas mais comuns são Wi-Fi do roteador reiniciando, troca de cômodo ou o paciente saindo de casa para uma consulta ou compras. Quatro horas cobrem essas situações com folga. Para ausências mais longas, a solução certa é o SPIFFS ou um cartão microSD no chip real (abaixo).

**Por que 16 bytes?** A primeira versão usava `float` e 20 bytes por amostra, com 3.600 + 400 posições. O linker recusou: a seção `.dram0.bss` estourou a DRAM em 1.536 bytes. Compactei a amostra: temperatura como inteiro x10 (36,7 °C vira 367), umidade em % inteiro (1 byte) e BPM em 1 byte. A precisão útil continua a mesma (o DHT22 mede com resolução de 0,1 °C) e coube com folga.

**O que acontece quando enche.** É um buffer circular: a amostra nova entra e a **mais antiga é descartada**, e o contador `descartadas` aparece no log. Para um monitor cardíaco o dado recente vale mais que o antigo, e a placa nunca para de coletar por falta de espaço. Os alertas, por estarem numa fila própria, só são descartados se houver mais de 360 amostras com alerta durante a mesma queda.

**No ESP32 físico.** A partição padrão de SPIFFS tem 1.441.792 bytes. Pela conta, isso daria cerca de 90 mil amostras de 16 bytes, uns 5 dias a cada 5 s (um pouco menos na prática, por causa do espaço que o próprio sistema de arquivos ocupa). É uma estimativa, não foi testada, porque o SPIFFS não persiste no simulador.

## 5. Como demonstrar no Wokwi

1. Iniciar com a chave na posição da direita (online): aparecem linhas `[LIVE]` e o LED verde acende.
2. Clicar no DHT22 e subir a temperatura para 38,5 °C: o LED vermelho acende.
3. Mover a chave para a esquerda (offline): linhas `[OFFLINE]` mostrando as filas crescendo.
4. Apertar a tecla B rápido (mais de 2 vezes por segundo) para gerar taquicardia ainda offline.
5. Voltar a chave para a direita: aparecem as linhas `[SYNC]`, primeiro os alertas, e no fim "Memória local limpa".

## 6. Teste no Wokwi (29/10/2026)

Rodei o firmware no projeto público https://wokwi.com/projects/479243731777480705. O log completo do Monitor Serial está em `data/log_serial_wokwi.txt`. O que ele mostra:

- **Partida sem internet.** A simulação começou com a chave para a esquerda. As amostras #1 a #5 foram para a fila de normais. Ao passar a chave para a direita, a placa conectou ao `broker.hivemq.com`, enviou as 5 pelo tópico `sync` e imprimiu "Memória local limpa".
- **Bradicardia.** Apertando B mais ou menos uma vez por segundo, o BPM ficou entre 47 e 50. Com 47 e 49 a placa marcou `bradicardia` (o limite é abaixo de 50) e o LED vermelho acendeu. Uns 6 s depois do último toque o BPM voltou a 0, como previsto.
- **Febre.** Com o DHT22 em 37,8 °C não houve alerta. Em 38,2, 38,5, 39,1 e 40,3 °C a placa marcou `febre`.
- **Sem movimento.** O MPU6050 ficou parado o teste todo. A partir de 122 s apareceu `sem_movimento` junto com a febre.
- **Queda com alertas.** Com a chave para a esquerda e a febre ativa, as amostras #22 a #25 foram para a fila de alertas, não para a de normais. Na volta, as 4 saíram no `sync` com o horário reconstruído: a diferença entre `ts` e `up` é a mesma (1793301916) em todas, ou seja, cada uma recebeu a hora real da leitura, 5 s uma da outra.
- **Queda do broker sem perder dado.** Duas vezes a conexão MQTT caiu sozinha (linhas `[MQTT] Conectando` sem mexer na chave). A placa reconectou no mesmo ciclo e a sequência continuou sem buraco (#13 para #14 e #20 para #21).

**Problema encontrado e corrigido.** Na primeira sincronização (#1 a #5) o `ts` saiu 0. A placa enviou o buffer no mesmo instante em que conectou, antes do NTP responder. Mudei `sincronizarPendentes()` para esperar o relógio por até 15 s antes de enviar. Se o NTP não responder nesse tempo, envia assim mesmo, porque alerta não pode ficar preso esperando a hora, e o campo `up` ainda permite ordenar.

**O que não apareceu nesse teste.** A taquicardia (o BPM chegou só a 109 apertando a tecla) e a prioridade dos alertas sobre as normais, porque nessa queda todas as amostras eram de alerta. Os dois apareceram nos testes seguintes.

## 7. Segundo e terceiro testes no Wokwi (30/10/2026)

Já com a correção do NTP e com o dashboard Node-RED aberto ao lado. Logs em `data/log_serial_wokwi_teste2.txt` e `data/log_serial_wokwi_teste3.txt`, prints em `docs/img/wokwi_*.png`.

- **Horário no sync corrigido.** Todas as amostras sincronizadas saíram com `ts` preenchido.
- **Prioridade dos alertas.** No teste 2 a fila tinha 1 alerta (#25, sem movimento) e 6 normais (#19 a #24). O alerta saiu primeiro, mesmo sendo a amostra mais nova.
- **Taquicardia.** Apertando B rápido, o BPM chegou a 164 e depois 189, com `taquicardia` e LED vermelho. A amostra #6 (taquicardia e febre juntas) foi guardada offline e chegou ao painel com a etiqueta "offline" no histórico.

**Segundo problema encontrado: rajada de sync perdida.** No teste 2 a placa mandou as 7 amostras pendentes em sequência e marcou todas como enviadas, mas o painel contou só 1. O mesmo aconteceu numa segunda queda. É o limite do QoS 0 (seção 5 do relatório da Parte 2): `publish()` retorna verdadeiro quando a mensagem é escrita na conexão, sem confirmação do broker. O simulador Python manda a mesma rajada e chega tudo, então o problema estava no envio seguido do ESP32 no Wokwi. Mudei o envio do buffer para uma amostra a cada 150 ms, deixando o `mqtt.loop()` rodar entre uma e outra. Com 2.880 amostras na fila, o sync completo leva uns 7 minutos, sem parar a coleta.

**Ainda não confirmado:** no teste 3 a queda foi curta e só 1 amostra ficou na fila, então a rajada com várias amostras ainda não foi repetida com a correção. A solução definitiva seria QoS 1 com confirmação do broker antes de apagar a amostra da fila.
