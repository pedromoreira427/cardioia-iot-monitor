"""
Lógica de risco do CardioIA (Ir Além 1).

Recebe uma amostra de sinais vitais (o mesmo JSON que o ESP32 publica) e
devolve um nível de risco com os motivos. As regras são simples de propósito:
cada uma tem um limite que dá para justificar e explicar para a equipe médica.
Um modelo de caixa-preta aqui atrapalharia, porque quem recebe o alerta
precisa saber por que ele foi disparado.

Níveis:
    normal   -> nada a fazer
    atencao  -> registrar e acompanhar (sem e-mail)
    alerta   -> e-mail para a equipe
    critico  -> e-mail com prioridade alta (combinação de sinais ruins)
"""
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Limites (justificativa no relatório do Ir Além 1)
# ---------------------------------------------------------------------------
# Frequência cardíaca de repouso em adultos: 60 a 100 bpm. Acima de 100 já é
# taquicardia pela definição clínica, mas um paciente andando pela casa passa
# disso facilmente. Por isso 100-120 é só "atenção" e acima de 120 (o valor
# do enunciado) vira alerta.
BPM_ATENCAO = 100
BPM_TAQUICARDIA = 120
# Abaixo de 50 bpm em repouso é bradicardia significativa para a maioria
# dos adultos (atletas são exceção, por isso não usamos 60).
BPM_BRADICARDIA = 50

# Temperatura axilar: 37,5 a 37,9 °C é estado febril; a partir de 38 °C é
# febre (mesmo valor do enunciado). 39,5 °C ou mais é febre alta.
TEMP_ATENCAO = 37.5
TEMP_FEBRE = 38.0
TEMP_FEBRE_ALTA = 39.5

# Ausência de movimento. Na vida real seria algo como 30 min (1800 s) parado
# durante o dia. Na demonstração usamos 120 s, igual ao firmware, para dar
# tempo de mostrar no vídeo.
SEM_MOV_ALERTA_S = 120

ORDEM = ["normal", "atencao", "alerta", "critico"]


@dataclass
class Avaliacao:
    nivel: str = "normal"
    motivos: list = field(default_factory=list)  # texto para pessoas (vai no e-mail)
    codigos: list = field(default_factory=list)  # identificador fixo de cada regra (para máquinas)

    def subir(self, nivel: str, motivo: str, codigo: str) -> None:
        """Acrescenta um motivo e sobe o nível, nunca desce."""
        self.motivos.append(motivo)
        self.codigos.append(codigo)
        if ORDEM.index(nivel) > ORDEM.index(self.nivel):
            self.nivel = nivel

    @property
    def dispara_email(self) -> bool:
        return self.nivel in ("alerta", "critico")

    def to_dict(self) -> dict:
        return {"nivel": self.nivel, "motivos": self.motivos, "codigos": self.codigos,
                "dispara_email": self.dispara_email}


def validar_amostra(d: dict) -> list:
    """Retorna a lista de erros. Lista vazia = amostra válida."""
    erros = []
    obrigatorios = {"id": str, "bpm": (int, float), "temp": (int, float), "semMov": (int, float)}
    for campo, tipo in obrigatorios.items():
        if campo not in d:
            erros.append(f"campo obrigatório ausente: {campo}")
        elif not isinstance(d[campo], tipo) or isinstance(d[campo], bool):
            erros.append(f"campo {campo} com tipo inválido")
    if erros:
        return erros
    # Faixas fisicamente possíveis: fora disso é defeito de sensor, não paciente.
    if not 0 <= d["bpm"] <= 250:
        erros.append("bpm fora da faixa possível (0 a 250)")
    if not 25 <= d["temp"] <= 45:
        erros.append("temp fora da faixa possível (25 a 45 °C)")
    if d["semMov"] < 0:
        erros.append("semMov não pode ser negativo")
    return erros


def avaliar_risco(d: dict) -> Avaliacao:
    """Aplica as regras sobre uma amostra já validada."""
    av = Avaliacao()
    bpm, temp, sem_mov = d["bpm"], d["temp"], d["semMov"]

    # Taquicardia / bradicardia. bpm == 0 significa "sem leitura de pulso"
    # (ninguém tocando o botão no simulador), não uma parada cardíaca: num
    # sensor real isso seria tratado como falha de contato do sensor.
    taqui = bpm > BPM_TAQUICARDIA
    if taqui:
        av.subir("alerta", f"taquicardia ({bpm} bpm > {BPM_TAQUICARDIA})", "taquicardia")
    elif bpm > BPM_ATENCAO:
        av.subir("atencao", f"frequência elevada ({bpm} bpm)", "fc_elevada")
    bradi = 0 < bpm < BPM_BRADICARDIA
    if bradi:
        av.subir("alerta", f"bradicardia ({bpm} bpm < {BPM_BRADICARDIA})", "bradicardia")
    if bpm == 0:
        av.subir("atencao", "sem leitura de pulso", "sem_pulso")

    # Febre
    febre = temp >= TEMP_FEBRE
    if temp >= TEMP_FEBRE_ALTA:
        av.subir("alerta", f"febre alta ({temp:.1f} °C)", "febre")
    elif febre:
        av.subir("alerta", f"febre ({temp:.1f} °C)", "febre")
    elif temp >= TEMP_ATENCAO:
        av.subir("atencao", f"estado febril ({temp:.1f} °C)", "estado_febril")

    # Ausência de movimento
    parado = sem_mov >= SEM_MOV_ALERTA_S
    if parado:
        av.subir("alerta", f"ausência de movimento há {int(sem_mov)} s", "sem_movimento")

    # Combinações que pioram o quadro:
    # - febre + taquicardia: sinais de infecção sistêmica (critério usado em
    #   triagem de sepse), exige resposta rápida;
    # - parado + pulso anormal: pode ser desmaio ou queda.
    if febre and taqui:
        av.subir("critico", "febre com taquicardia", "febre_taquicardia")
    if parado and (taqui or bradi):
        av.subir("critico", "sem movimento com frequência cardíaca anormal", "parado_fc_anormal")
    return av
