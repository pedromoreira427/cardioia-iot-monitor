# Instalar e rodar o Node-RED no Windows (máquina com pouca memória)

Este passo a passo usa só o Node-RED e o pacote de dashboard clássico (`node-red-dashboard`), que são leves. Nada de Docker nem Grafana local.

## 1. Conferir o Node.js

Abra o PowerShell e rode:

```bash
node --version
```

Precisa aparecer uma versão (na minha máquina é a v24). Se der erro, instale o Node.js LTS em https://nodejs.org e abra um PowerShell novo.

## 2. Instalar numa pasta própria (recomendado)

Instalar numa pasta separada não mexe no resto do sistema e, se der problema, é só apagar a pasta.

```bash
mkdir C:\nodered
```

```bash
cd C:\nodered
```

```bash
npm init -y
```

```bash
npm install node-red@4 node-red-dashboard
```

A instalação leva alguns minutos. Avisos (`npm warn`) são normais.

## 3. Rodar

Sempre de dentro de `C:\nodered`:

```bash
npx node-red --userDir C:\nodered\userdir
```

Espere aparecer `Server now running at http://127.0.0.1:1880/`. Deixe essa janela aberta: fechar a janela desliga o Node-RED. Para parar, use `Ctrl + C`.

## 4. Importar o fluxo do CardioIA

1. Abra http://127.0.0.1:1880 no navegador (é o editor).
2. Menu (as três linhas no canto superior direito) > **Importar**.
3. Clique em **selecionar um arquivo para importar** e escolha `src/node-red/flows.json` deste repositório.
4. Clique em **Importar**.
5. Clique em **Implementar** (Deploy), o botão vermelho no topo.

Os nós MQTT devem mostrar **conectado** em verde, embaixo de cada um.

## 5. Abrir o dashboard

Abra http://127.0.0.1:1880/ui

Para aparecer dado, alguém precisa publicar nos tópicos: o ESP32 no Wokwi ou o simulador Python (item 7).

## 6. Dicas para economizar memória

- Depois do Deploy, feche a aba do editor e deixe aberta só a do dashboard (`/ui`). O editor é a parte mais pesada.
- Feche outras abas e programas enquanto grava o vídeo.
- Não instale Grafana local. O Grafana Cloud é opcional no enunciado e roda no navegador.
- Se o computador ficar lento, pare o Node-RED com `Ctrl + C` e rode de novo só quando for usar.

## 7. Testar sem o Wokwi

Com o Node-RED rodando, em outro PowerShell, na pasta do repositório:

```bash
pip install paho-mqtt
```

```bash
python src/simulador/simulador_esp32.py
```

O simulador publica o mesmo JSON do ESP32. O cenário padrão passa por normal, taquicardia, período offline e sincronização do buffer.

## 8. Trocar para o HiveMQ Cloud (opcional)

O fluxo vem configurado com o broker público `broker.hivemq.com`, porta 1883, sem senha. Para usar o seu cluster do HiveMQ Cloud:

1. No editor, dê dois cliques num nó MQTT (por exemplo "vitais (ao vivo)") e clique no lápis ao lado do servidor.
2. Em **Servidor**, coloque o endereço do cluster (aparece em Overview no HiveMQ Cloud, termina em `.hivemq.cloud`).
3. Porta **8883** e marque **Usar TLS**.
4. Na aba **Segurança**, digite usuário e senha criados em Access Management no HiveMQ Cloud.
5. **Atualizar** e **Implementar**.

A senha fica só no Node-RED, no arquivo `flows_cred.json` dentro de `C:\nodered\userdir`. Esse arquivo está no `.gitignore` e não deve ir para o GitHub. Se exportar o fluxo de novo, as credenciais não vão junto no `flows.json`.

Lembre que o ESP32 também precisa apontar para o mesmo broker (arquivo `segredos.h`, ver `src/esp32/sketch/segredos.exemplo.h`). Os dois lados precisam estar no mesmo broker para os dados aparecerem.

## 9. Problemas comuns

**"Error: port in use" ou a porta 1880 está ocupada.** Já tem um Node-RED aberto em outra janela. Feche a outra janela, ou rode numa porta diferente:

```bash
npx node-red --userDir C:\nodered\userdir --port 1881
```

e abra http://127.0.0.1:1881/ui

**Nó MQTT mostra "desconectado" (Disconnected).** Confira a internet. Se estiver usando HiveMQ Cloud, confira endereço, porta 8883, TLS marcado, usuário e senha. Redes de empresa ou faculdade às vezes bloqueiam as portas 1883 e 8883; teste em outra rede.

**Dashboard abre mas fica vazio ("aguardando dados").** O nó está conectado, mas nada chega. Causas mais comuns:

- ninguém está publicando: rode o simulador ou dê Play no Wokwi;
- tópico diferente: o firmware e o fluxo usam `cardioia/rm568262/paciente01/...`. Se mudar num lado, mude no outro;
- brokers diferentes: o ESP32 num broker e o Node-RED em outro.

**Dashboard com layout quebrado depois de importar.** Atualize a página com `Ctrl + F5`.
