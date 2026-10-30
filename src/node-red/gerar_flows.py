"""
Gera o flows.json do dashboard Node-RED do CardioIA.

Por que gerar por script em vez de montar só arrastando nós: o fluxo fica
versionado de forma legível, dá para revisar as regras de alerta aqui e
recriar o arquivo idêntico. Depois de importado no Node-RED, ele pode ser
editado normalmente pela interface.

Visual inspirado em monitor de beira de leito: fundo escuro, um número grande
por sinal vital e a prioridade do alarme na cor (amarelo = atenção, laranja =
alerta, vermelho = crítico), sempre com ícone e texto junto, para não depender
só da cor (daltonismo).

Uso: python gerar_flows.py   (cria flows.json na mesma pasta)
"""
import json
from pathlib import Path

TOPICO = "cardioia/rm568262/paciente01"
ABA = "f1a0000000000001"
BROKER = "b1a0000000000001"
UI_BASE = "u1a0000000000001"
UI_TAB = "t1a0000000000001"
G_MON = "g1a0000000000001"
G_TEND = "g1a0000000000002"
G_MED = "g1a0000000000003"

# Cores. A cor de cada série (FC azul, temperatura laranja) é a mesma no
# gráfico e na faixa do cartão, para o olho ligar um ao outro. As cores de
# estado ficam reservadas para alarme e nunca são usadas como série.
COR_FC = "#3987e5"
COR_TEMP = "#d95926"
FUNDO_PAGINA = "#111110"
FUNDO_CARTAO = "#1a1a19"
BORDA = "#2c2c2a"
TEXTO = "#f0efec"
TEXTO_2 = "#c3c2b7"

# Regras da camada fog: mesmos limites do firmware e do Ir Além 1 (risco.py).
# Se a placa estiver com limite desatualizado, o Node-RED confere de novo.
FUNC_VITAIS = r"""
const L = { fcAtencao: 100, taqui: 120, bradi: 50, tempAtencao: 37.5, febre: 38.0,
            febreAlta: 39.5, semMov: 120 };

const d = msg.payload;
if (typeof d !== 'object' || d === null || d.bpm === undefined) {
    node.warn('Mensagem fora do formato esperado: ' + JSON.stringify(d));
    return null;
}

// Nível de cada sinal. "sem" = bpm 0, ninguém apertando o botão: mostro
// "sem leitura" em vez de disparar alarme a cada 5 s na demonstração.
let fc = { nivel: 'normal', estado: 'Normal' };
if (d.bpm === 0) fc = { nivel: 'sem', estado: 'Sem leitura' };
else if (d.bpm > L.taqui) fc = { nivel: 'alerta', estado: 'Taquicardia' };
else if (d.bpm < L.bradi) fc = { nivel: 'alerta', estado: 'Bradicardia' };
else if (d.bpm > L.fcAtencao) fc = { nivel: 'atencao', estado: 'FC elevada' };

let temp = { nivel: 'normal', estado: 'Normal' };
if (d.temp >= L.febreAlta) temp = { nivel: 'alerta', estado: 'Febre alta' };
else if (d.temp >= L.febre) temp = { nivel: 'alerta', estado: 'Febre' };
else if (d.temp >= L.tempAtencao) temp = { nivel: 'atencao', estado: 'Estado febril' };

let mov = d.semMov >= L.semMov ? { nivel: 'alerta', estado: 'Sem movimento' }
                               : { nivel: 'normal', estado: 'Normal' };

// Nível geral: o pior dos três. Crítico é a combinação perigosa, igual ao
// Ir Além 1: febre com taquicardia, ou paciente parado com FC anormal.
const ordem = ['normal', 'sem', 'atencao', 'alerta', 'critico'];
let nivel = [fc, temp, mov].map(x => x.nivel)
    .reduce((a, b) => ordem.indexOf(b) > ordem.indexOf(a) ? b : a, 'normal');
if (nivel === 'sem') nivel = 'normal';
const febre = d.temp >= L.febre;
const fcAnormal = d.bpm > L.taqui || (d.bpm > 0 && d.bpm < L.bradi);
if ((febre && d.bpm > L.taqui) || (d.semMov >= L.semMov && fcAnormal)) nivel = 'critico';

const motivos = [];
if (fc.nivel === 'alerta' || fc.nivel === 'atencao') motivos.push(fc.estado + ' (' + d.bpm + ' bpm)');
if (temp.nivel !== 'normal') motivos.push(temp.estado + ' (' + d.temp.toFixed(1).replace('.', ',') + ' °C)');
if (mov.nivel !== 'normal') motivos.push('Sem movimento há ' + d.semMov + ' s');
// A placa disse que é alerta mas a fog não achou motivo: respeita a placa.
if (d.alerta === true && motivos.length === 0) {
    nivel = 'alerta';
    motivos.push('Alerta da placa: ' + (d.motivos || 'sem detalhe'));
}

// bpm 0 não entra no gráfico para não desenhar quedas falsas até zero.
const bpmGrafico = d.bpm > 0 ? { topic: 'BPM', payload: d.bpm } : null;
const tempGrafico = { topic: 'Temperatura', payload: d.temp };
const painel = { topic: 'vitais', payload: { d: d, fc: fc, temp: temp, mov: mov,
                                             nivel: nivel, motivos: motivos } };
// Medidores (gauge): FC só quando há leitura, para o ponteiro não cair a zero.
const bpmMedidor = d.bpm > 0 ? { payload: d.bpm } : null;
const tempMedidor = { payload: d.temp };
return [bpmGrafico, tempGrafico, painel, bpmMedidor, tempMedidor];
"""

FUNC_STATUS = r"""
// Status vem retido do broker. "offline" pode ser publicado pela placa ao
// desligar a chave ou pelo próprio broker (Last Will) se a placa sumir.
return { topic: 'status', payload: String(msg.payload).trim() === 'online' };
"""

FUNC_SYNC = r"""
// Amostras que ficaram guardadas no ESP32 enquanto estava offline.
return { topic: 'sync', payload: msg.payload };
"""

# Junta as três entradas num único estado e monta o que o painel mostra.
# O estado fica no contexto do nó, então ao recarregar a página o painel
# volta completo (o template reenvia a última mensagem).
FUNC_PAINEL = r"""
const s = context.get('s') || { online: null, vit: null, sync: { total: 0, ultima: '' },
                                historico: [], chaveAnterior: '' };
const hora = ts => (ts ? new Date(ts * 1000) : new Date()).toLocaleTimeString('pt-BR');
const virgula = n => n.toFixed(1).replace('.', ',');

if (msg.topic === 'status') s.online = msg.payload;

if (msg.topic === 'vitais') {
    const v = msg.payload;
    s.vit = v;
    // Amostra ao vivo chegando prova que a placa está conectada, mesmo que
    // o último status retido no broker seja um "offline" antigo.
    s.online = true;
    s.atualizado = hora(v.d.ts);
    // Histórico: registra só quando o tipo de problema muda (sem olhar o
    // valor), senão a mesma febre entraria de novo a cada 5 s.
    const chave = v.nivel === 'normal' ? '' : [v.nivel, v.fc.estado, v.temp.estado, v.mov.estado].join('|');
    if (chave && chave !== s.chaveAnterior) {
        s.historico.unshift({ hora: hora(v.d.ts), nivel: v.nivel, texto: v.motivos.join(' · '),
                              origem: 'ao vivo' });
    }
    s.chaveAnterior = chave;
}

if (msg.topic === 'sync') {
    const d = msg.payload;
    s.sync.total += 1;
    s.sync.ultima = '#' + d.seq + (d.alerta ? ' com alerta' : ' normal') + ', lida às ' + hora(d.ts);
    if (d.alerta) {
        // A placa manda códigos ("febre,sem_movimento"); aqui viram texto.
        const nomes = { taquicardia: 'Taquicardia', bradicardia: 'Bradicardia', febre: 'Febre',
                        sem_movimento: 'Sem movimento' };
        const texto = (d.motivos || '').split(',').filter(Boolean).map(c => nomes[c] || c).join(' · ');
        s.historico.unshift({ hora: hora(d.ts), nivel: 'alerta', texto: texto || 'Alerta', origem: 'offline' });
    }
}
s.historico = s.historico.slice(0, 6);
context.set('s', s);

// ---- modelo de tela ----
const rotulos = { normal: 'Sinais dentro dos limites', atencao: 'Atenção', alerta: 'Alerta',
                  critico: 'Crítico' };
const v = s.vit;
const tela = {
    online: s.online,
    atualizado: s.atualizado || '',
    seq: v ? v.d.seq : null,
    sync: s.sync,
    historico: s.historico,
    nivel: v ? v.nivel : 'aguardando',
    titulo: v ? rotulos[v.nivel] : 'Aguardando dados do dispositivo',
    detalhe: v ? v.motivos.join(' · ') : 'Nenhuma amostra recebida ainda.',
    cartoes: []
};
if (v) {
    const d = v.d;
    const parado = d.semMov >= 60 ? Math.floor(d.semMov / 60) + ' min ' + (d.semMov % 60) : String(d.semMov);
    tela.cartoes = [
        { rotulo: 'Frequência cardíaca', valor: d.bpm > 0 ? String(d.bpm) : '--', unidade: 'bpm',
          faixa: 'normal de 50 a 100', nivel: v.fc.nivel, estado: v.fc.estado, cor: '#3987e5', destaque: true },
        { rotulo: 'Temperatura', valor: virgula(d.temp), unidade: '°C', faixa: 'febre a partir de 38,0',
          nivel: v.temp.nivel, estado: v.temp.estado, cor: '#d95926' },
        { rotulo: 'Parado há', valor: parado, unidade: 's', faixa: 'alerta a partir de 2 min',
          nivel: v.mov.nivel, estado: v.mov.estado, cor: '' },
        { rotulo: 'Umidade do ar', valor: d.umid.toFixed(0), unidade: '%', faixa: 'referência do ambiente',
          nivel: 'info', estado: 'Ambiente', cor: '' }
    ];
}
return { payload: tela };
"""

# Template do painel (AngularJS, que é o que o dashboard clássico usa).
TEMPLATE_PAINEL = r"""
<style>
  .cio { color:#f0efec; font-family:'Segoe UI',Roboto,system-ui,sans-serif; padding:4px 2px 8px; }
  .cio * { box-sizing:border-box; }
  .cio-topo { display:flex; justify-content:space-between; align-items:flex-start; gap:12px; margin-bottom:14px; }
  .cio-pac { font-size:22px; font-weight:600; line-height:1.2; }
  .cio-sub { font-size:13px; color:#a3a29a; margin-top:2px; }
  .cio-dir { text-align:right; font-size:13px; color:#c3c2b7; }
  .cio-pill { display:inline-flex; align-items:center; gap:6px; padding:4px 10px; border-radius:999px;
              font-size:13px; font-weight:600; border:1px solid #3a3a37; white-space:nowrap; }
  .cio-pill .pt { width:8px; height:8px; border-radius:50%; background:#8a8983; }
  .cio-pill.on .pt { background:#0ca30c; box-shadow:0 0 0 3px rgba(12,163,12,.25); }
  .cio-pill.off .pt { background:transparent; border:2px solid #8a8983; }
  .cio-dir .hora { margin-top:6px; }

  .cio-banner { display:flex; gap:12px; align-items:center; padding:12px 14px; border-radius:10px;
                background:#222220; border:1px solid #2c2c2a; border-left-width:6px; margin-bottom:14px; }
  .cio-banner .ic { font-size:22px; width:24px; text-align:center; }
  .cio-banner .t1 { font-size:17px; font-weight:600; }
  .cio-banner .t2 { font-size:14px; color:#c3c2b7; margin-top:2px; }
  .cio-banner.normal { border-left-color:#0ca30c; } .cio-banner.normal .ic { color:#0ca30c; }
  .cio-banner.aguardando { border-left-color:#8a8983; } .cio-banner.aguardando .ic { color:#8a8983; }
  .cio-banner.atencao { border-left-color:#fab219; background:#2a2414; } .cio-banner.atencao .ic { color:#fab219; }
  .cio-banner.alerta { border-left-color:#ec835a; background:#2d1d16; } .cio-banner.alerta .ic { color:#ec835a; }
  .cio-banner.critico { border-left-color:#d03b3b; background:#351717; } .cio-banner.critico .ic { color:#ff6b6b; }
  .cio-banner.alerta .ic, .cio-banner.critico .ic { animation:cio-pisca 1s steps(2) infinite; }
  @keyframes cio-pisca { 50% { opacity:.25; } }
  @media (prefers-reduced-motion: reduce) { .cio-banner .ic { animation:none !important; } }

  .cio-grade { display:grid; grid-template-columns:1fr 1fr; gap:10px; }
  .cio-card { background:#222220; border:1px solid #2c2c2a; border-radius:10px; padding:12px 14px;
              border-top:3px solid #2c2c2a; }
  .cio-card.atencao { border-top-color:#fab219; } .cio-card.alerta { border-top-color:#ec835a; }
  .cio-rot { display:flex; align-items:center; gap:8px; font-size:13px; color:#c3c2b7; }
  .cio-rot .serie { width:12px; height:3px; border-radius:2px; }
  .cio-val { margin-top:6px; display:flex; align-items:baseline; gap:6px; }
  .cio-val .n { font-size:34px; font-weight:600; line-height:1; }
  .cio-card.destaque .cio-val .n { font-size:52px; }
  .cio-val .u { font-size:15px; color:#a3a29a; }
  .cio-pe { display:flex; justify-content:space-between; align-items:center; gap:8px; margin-top:10px; }
  .cio-faixa { font-size:12px; color:#8a8983; }
  .cio-est { font-size:12px; font-weight:600; padding:2px 8px; border-radius:999px; white-space:nowrap;
             background:#2c2c2a; color:#c3c2b7; }
  .cio-est.normal { color:#7fd67f; } .cio-est.atencao { color:#1a1a19; background:#fab219; }
  .cio-est.alerta { color:#1a1a19; background:#ec835a; }

  .cio-baixo { display:grid; grid-template-columns:1fr 1.6fr; gap:10px; margin-top:10px; }
  .cio-h { font-size:13px; color:#c3c2b7; margin-bottom:8px; }
  .cio-sync .n { font-size:34px; font-weight:600; line-height:1; }
  .cio-sync .u { font-size:13px; color:#a3a29a; margin-left:4px; }
  .cio-sync .ult { font-size:12px; color:#8a8983; margin-top:8px; }
  .cio-hist { list-style:none; margin:0; padding:0; }
  .cio-hist li { display:flex; gap:8px; align-items:baseline; font-size:13px; padding:5px 0;
                 border-bottom:1px solid #2c2c2a; }
  .cio-hist li:last-child { border-bottom:none; }
  .cio-hist .hr { color:#8a8983; font-variant-numeric:tabular-nums; flex:none; }
  .cio-hist .tag { font-size:11px; color:#8a8983; border:1px solid #3a3a37; border-radius:4px; padding:0 4px; flex:none; }
  .cio-hist .ic { flex:none; width:14px; text-align:center; }
  .cio-hist .atencao .ic { color:#fab219; } .cio-hist .alerta .ic { color:#ec835a; } .cio-hist .critico .ic { color:#ff6b6b; }
  .cio-vazio { font-size:13px; color:#8a8983; }
  @media (max-width: 560px) { .cio-grade, .cio-baixo { grid-template-columns:1fr; } }
</style>

<div class="cio" ng-init="ic = {normal:'fa-check-circle', aguardando:'fa-clock-o', atencao:'fa-exclamation-triangle', alerta:'fa-exclamation-circle', critico:'fa-bell'}">
  <div class="cio-topo">
    <div>
      <div class="cio-pac">Paciente 01</div>
      <div class="cio-sub">CardioIA · monitor vestível (ESP32)</div>
    </div>
    <div class="cio-dir">
      <span class="cio-pill" ng-class="{on: msg.payload.online === true, off: msg.payload.online !== true}">
        <span class="pt"></span>
        <span ng-if="msg.payload.online === true">Dispositivo online</span>
        <span ng-if="msg.payload.online === false">Offline, guardando na placa</span>
        <span ng-if="msg.payload.online === null || msg.payload.online === undefined">Sem status</span>
      </span>
      <div class="hora" ng-if="msg.payload.seq">amostra #{{msg.payload.seq}} · {{msg.payload.atualizado}}</div>
    </div>
  </div>

  <div class="cio-banner {{msg.payload.nivel || 'aguardando'}}" role="status">
    <i class="ic fa {{ic[msg.payload.nivel || 'aguardando']}}"></i>
    <div>
      <div class="t1">{{msg.payload.titulo || 'Aguardando dados do dispositivo'}}</div>
      <div class="t2" ng-if="msg.payload.detalhe">{{msg.payload.detalhe}}</div>
    </div>
  </div>

  <div class="cio-grade">
    <div class="cio-card {{c.nivel}}" ng-class="{destaque: c.destaque}" ng-repeat="c in msg.payload.cartoes">
      <div class="cio-rot"><span class="serie" ng-if="c.cor" ng-style="{background: c.cor}"></span>{{c.rotulo}}</div>
      <div class="cio-val"><span class="n">{{c.valor}}</span><span class="u">{{c.unidade}}</span></div>
      <div class="cio-pe">
        <span class="cio-faixa">{{c.faixa}}</span>
        <span class="cio-est {{c.nivel}}">
          <i class="fa" ng-class="{'fa-check': c.nivel=='normal', 'fa-exclamation-triangle': c.nivel=='atencao', 'fa-exclamation-circle': c.nivel=='alerta', 'fa-minus': c.nivel=='sem' || c.nivel=='info'}"></i>
          {{c.estado}}
        </span>
      </div>
    </div>
  </div>

  <div class="cio-baixo">
    <div class="cio-card cio-sync">
      <div class="cio-h">Buffer offline sincronizado</div>
      <span class="n">{{msg.payload.sync.total || 0}}</span><span class="u">amostras</span>
      <div class="ult">{{msg.payload.sync.ultima || 'nenhuma amostra pendente recebida'}}</div>
    </div>
    <div class="cio-card">
      <div class="cio-h">Histórico de alertas</div>
      <div class="cio-vazio" ng-if="!msg.payload.historico.length">Nenhum alerta desde que o painel abriu.</div>
      <ul class="cio-hist">
        <li class="{{h.nivel}}" ng-repeat="h in msg.payload.historico">
          <i class="ic fa {{ic[h.nivel]}}"></i>
          <span class="hr">{{h.hora}}</span>
          <span>{{h.texto}}</span>
          <span class="tag" ng-if="h.origem === 'offline'">offline</span>
        </li>
      </ul>
    </div>
  </div>
</div>
"""

# CSS da página inteira: o tema do dashboard não chega a todos os detalhes.
TEMPLATE_GLOBAL = r"""
<style>
  body, md-content, .nr-dashboard-theme md-content { background:#111110 !important; }
  .nr-dashboard-theme ui-card-panel { border-radius:12px !important; border:1px solid #2c2c2a !important; }
  .nr-dashboard-theme ui-card-panel p.nr-dashboard-cardtitle { color:#c3c2b7 !important; font-size:14px !important;
      font-weight:600 !important; text-transform:none !important; }
  .nr-dashboard-theme ui-card-panel md-card { background:transparent !important; }
  .nr-dashboard-template { overflow:visible !important; }
  .nr-dashboard-chart-title { font-size:14px !important; font-weight:600 !important; color:#c3c2b7 !important;
      text-align:left !important; padding-left:8px; }
</style>
<script>
// O gráfico do dashboard clássico (Chart.js) usa a cor do texto em tudo.
// Aqui deixo grade e eixos mais apagados, para o dado aparecer primeiro.
(function () {
  setInterval(function () {
    if (!window.Chart || !Chart.instances) return;
    Object.keys(Chart.instances).forEach(function (k) {
      var c = Chart.instances[k];
      if (c.$cardioia || !c.options.scales) return;
      ['xAxes', 'yAxes'].forEach(function (eixo) {
        (c.options.scales[eixo] || []).forEach(function (s) {
          s.gridLines.color = 'rgba(240,239,236,0.06)';
          s.gridLines.zeroLineColor = 'rgba(240,239,236,0.12)';
          s.ticks.fontColor = '#8a8983';
        });
      });
      c.$cardioia = true;
      c.update(0);
    });
  }, 1000);
})();
</script>
"""


def gauge(id_, titulo, unidade, ordem, minimo, maximo, seg1, seg2, y):
    return {
        "id": id_, "type": "ui_gauge", "z": ABA, "name": titulo, "group": G_MED, "order": ordem,
        "width": 6, "height": 4, "gtype": "gage", "title": titulo, "label": unidade,
        "format": "{{value}}", "min": minimo, "max": maximo,
        "colors": ["#0ca30c", "#fab219", "#d03b3b"], "seg1": seg1, "seg2": seg2,
        "diff": False, "className": "", "x": 830, "y": y, "wires": [],
    }


def chart(id_, label, ordem, ymin, ymax, cor, y):
    return {
        "id": id_, "type": "ui_chart", "z": ABA, "name": label, "group": G_TEND, "order": ordem,
        "width": 12, "height": 6, "label": label, "chartType": "line", "legend": "false",
        "xformat": "HH:mm:ss", "interpolate": "linear", "nodata": "aguardando dados",
        "dot": True, "ymin": ymin, "ymax": ymax, "removeOlder": "5", "removeOlderPoints": "",
        "removeOlderUnit": "60", "cutout": 0, "useOneColor": False, "useUTC": False,
        "colors": [cor] * 9, "outputs": 1, "useDifferentColor": False, "className": "",
        "x": 830, "y": y, "wires": [[]],
    }


def mqtt_in(id_, nome, sufixo, tipo, destino, y):
    return {
        "id": id_, "type": "mqtt in", "z": ABA, "name": nome, "topic": f"{TOPICO}/{sufixo}",
        "qos": "1", "datatype": tipo, "broker": BROKER, "nl": False, "rap": True, "rh": 0,
        "inputs": 0, "x": 160, "y": y, "wires": [[destino]],
    }


def funcao(id_, nome, codigo, saidas, ligacoes, y):
    return {
        "id": id_, "type": "function", "z": ABA, "name": nome, "func": codigo.strip(),
        "outputs": saidas, "timeout": 0, "noerr": 0, "initialize": "", "finalize": "", "libs": [],
        "x": 450, "y": y, "wires": ligacoes,
    }


def estado_tema():
    """Cores do tema escuro do dashboard (barra, fundo, cartões e texto)."""
    valores = {
        "base-font": "Segoe UI,Roboto,system-ui,sans-serif", "base-color": COR_FC,
        "page-backgroundColor": FUNDO_PAGINA, "page-titlebar-backgroundColor": FUNDO_CARTAO,
        "page-sidebar-backgroundColor": FUNDO_CARTAO, "group-backgroundColor": FUNDO_CARTAO,
        "group-textColor": TEXTO_2, "group-borderColor": BORDA, "widget-textColor": TEXTO,
        "widget-backgroundColor": COR_FC, "widget-borderColor": BORDA,
    }
    return {k: {"default": v, "value": v, "edited": True} for k, v in valores.items()}


nos = [
    {"id": ABA, "type": "tab", "label": "CardioIA Fase 3", "disabled": False,
     "info": "Recebe os sinais vitais do ESP32 via MQTT, confere os limites (camada fog) e mostra o dashboard em /ui."},
    {"id": "c1a0000000000001", "type": "comment", "z": ABA, "name": "ESP32 -> broker MQTT -> Node-RED (fog) -> dashboard",
     "info": "", "x": 250, "y": 40, "wires": []},

    # Amostras ao vivo: regras fog, gráficos e painel
    mqtt_in("m1a0000000000001", "vitais (ao vivo)", "vitais", "json", "fn10000000000001", 120),
    funcao("fn10000000000001", "Avaliar vitais (regras fog)", FUNC_VITAIS, 5,
           [["ch10000000000001"], ["ch10000000000002"], ["fn10000000000004"],
            ["ga10000000000001"], ["ga10000000000002"]], 120),
    # Medidores pedidos no enunciado. Faixas iguais às do Ir Além 1:
    # verde normal, amarelo atenção, vermelho alerta.
    gauge("ga10000000000001", "Frequência cardíaca", "bpm", 1, 40, 180, "100", "120", 300),
    gauge("ga10000000000002", "Temperatura", "°C", 2, 34, 41, "37.5", "38", 340),
    chart("ch10000000000001", "Frequência cardíaca (bpm)", 1, "40", "180", COR_FC, 80),
    chart("ch10000000000002", "Temperatura corporal (°C)", 2, "34", "41", COR_TEMP, 120),

    # O ui_chart guarda os pontos mesmo depois de um novo deploy. Mandar uma
    # lista vazia ao iniciar limpa os gráficos, para não misturar testes.
    {"id": "in10000000000001", "type": "inject", "z": ABA, "name": "Limpar gráficos ao iniciar",
     "props": [{"p": "payload"}], "repeat": "", "crontab": "", "once": True, "onceDelay": "1",
     "topic": "", "payload": "[]", "payloadType": "json", "x": 470, "y": 40,
     "wires": [["ch10000000000001", "ch10000000000002"]]},

    # Status da placa (retido + Last Will)
    mqtt_in("m1a0000000000002", "status da placa", "status", "utf8", "fn10000000000002", 200),
    funcao("fn10000000000002", "Status online/offline", FUNC_STATUS, 1, [["fn10000000000004"]], 200),

    # Pendentes que chegam do buffer offline
    mqtt_in("m1a0000000000003", "sync (buffer offline)", "sync", "json", "fn10000000000003", 260),
    funcao("fn10000000000003", "Amostra sincronizada", FUNC_SYNC, 1, [["fn10000000000004"]], 260),

    # Junta tudo e desenha o painel
    funcao("fn10000000000004", "Montar painel", FUNC_PAINEL, 1, [["tp10000000000001"]], 200),
    {"id": "tp10000000000001", "type": "ui_template", "z": ABA, "group": G_MON, "name": "Painel do paciente",
     "order": 1, "width": 12, "height": 13, "format": TEMPLATE_PAINEL.strip(), "storeOutMessages": True,
     "fwdInMessages": False, "resendOnRefresh": True, "templateScope": "local", "className": "",
     "x": 850, "y": 200, "wires": [[]]},
    {"id": "tp10000000000002", "type": "ui_template", "z": ABA, "group": "", "name": "Estilo da página",
     "order": 0, "width": 0, "height": 0, "format": TEMPLATE_GLOBAL.strip(), "storeOutMessages": False,
     "fwdInMessages": False, "resendOnRefresh": False, "templateScope": "global", "className": "",
     "x": 850, "y": 320, "wires": [[]]},

    # Configurações (broker e dashboard)
    {"id": BROKER, "type": "mqtt-broker", "name": "HiveMQ público (demo)", "broker": "broker.hivemq.com",
     "port": "1883", "clientid": "", "autoConnect": True, "usetls": False, "protocolVersion": "4",
     "keepalive": "60", "cleansession": True, "autoUnsubscribe": True,
     "birthTopic": "", "birthQos": "0", "birthRetain": "false", "birthPayload": "", "birthMsg": {},
     "closeTopic": "", "closeQos": "0", "closeRetain": "false", "closePayload": "", "closeMsg": {},
     "willTopic": "", "willQos": "0", "willRetain": "false", "willPayload": "", "willMsg": {},
     "userProps": "", "sessionExpiry": ""},
    {"id": UI_BASE, "type": "ui_base",
     "theme": {"name": "theme-dark",
               "lightTheme": {"default": "#0094CE", "baseColor": "#0094CE",
                              "baseFont": "Segoe UI,Roboto,system-ui,sans-serif", "edited": False},
               "darkTheme": {"default": "#097479", "baseColor": COR_FC,
                             "baseFont": "Segoe UI,Roboto,system-ui,sans-serif", "edited": True},
               "customTheme": {"name": "Untitled Theme 1", "default": "#4B7930", "baseColor": "#4B7930",
                               "baseFont": "Segoe UI,Roboto,system-ui,sans-serif"},
               "themeState": estado_tema(),
               "angularTheme": {"primary": "blue", "accents": "blue", "warn": "red",
                                "background": "grey", "palette": "dark"}},
     "site": {"name": "CardioIA", "hideToolbar": "false", "allowSwipe": "false", "lockMenu": "false",
              "allowTempTheme": "false", "dateFormat": "DD/MM/YYYY", "sizes":
              {"sx": 48, "sy": 48, "gx": 10, "gy": 10, "cx": 10, "cy": 10, "px": 0, "py": 0}}},
    {"id": UI_TAB, "type": "ui_tab", "name": "CardioIA · Monitoramento contínuo", "icon": "favorite",
     "order": 1, "disabled": False, "hidden": False},
    {"id": G_MON, "type": "ui_group", "name": "Paciente", "tab": UI_TAB, "order": 1,
     "disp": False, "width": 12, "collapse": False, "className": ""},
    {"id": G_MED, "type": "ui_group", "name": "Medidores", "tab": UI_TAB, "order": 2,
     "disp": True, "width": 12, "collapse": False, "className": ""},
    {"id": G_TEND, "type": "ui_group", "name": "Tendência dos últimos 5 minutos", "tab": UI_TAB, "order": 3,
     "disp": True, "width": 12, "collapse": False, "className": ""},
]

saida = Path(__file__).with_name("flows.json")
saida.write_text(json.dumps(nos, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"{saida.name} gerado com {len(nos)} nós")
