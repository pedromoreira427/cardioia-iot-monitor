"""
API REST do CardioIA (Ir Além 1), feita com Flask.

Escolhi Flask em vez de FastAPI porque instala menos dependências e roda
bem na minha máquina de pouca memória. Os dados ficam num SQLite (um arquivo
só, sem servidor de banco).

Rotas (todas em JSON):
    GET  /api/v1/saude                      -> a API está no ar?
    POST /api/v1/vitais                     -> recebe uma amostra, avalia o risco e dispara e-mail se precisar
    GET  /api/v1/vitais?paciente=&limite=   -> últimas amostras
    GET  /api/v1/vitais/<id>                -> uma amostra
    GET  /api/v1/alertas?paciente=          -> só as amostras com nível alerta ou crítico
    GET  /api/v1/pacientes/<id>/resumo      -> números agregados do paciente

As rotas de escrita e leitura de dados pedem o cabeçalho X-API-Key. O valor
vem da variável de ambiente CARDIOIA_API_KEY (no .env, fora do Git).

Rodar:  python api.py      (sobe em http://127.0.0.1:5000)
"""
import json
import os
import sqlite3
import time
from functools import wraps
from pathlib import Path

from flask import Flask, g, jsonify, request

import notificador
import risco

PASTA = Path(__file__).parent
CHAVE_PADRAO_DEV = "dev-local-troque-no-env"  # só para rodar na própria máquina


def carregar_env(caminho: Path = PASTA / ".env") -> None:
    """Lê um .env simples (CHAVE=valor) sem depender de biblioteca extra."""
    if not caminho.exists():
        return
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            k, v = linha.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


ESQUEMA = """
CREATE TABLE IF NOT EXISTS amostras (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    paciente   TEXT    NOT NULL,
    seq        INTEGER,
    ts         INTEGER,
    up         INTEGER,
    bpm        INTEGER NOT NULL,
    temp       REAL    NOT NULL,
    umid       REAL,
    sem_mov    INTEGER NOT NULL,
    origem     TEXT,
    nivel      TEXT    NOT NULL,
    motivos    TEXT    NOT NULL,
    recebido   INTEGER NOT NULL,
    -- o ESP32 pode reenviar a mesma amostra se a conexão cair no meio do sync;
    -- esta restrição faz a API ignorar a duplicata em vez de gravar duas vezes
    UNIQUE (paciente, seq, up)
);
CREATE INDEX IF NOT EXISTS idx_paciente ON amostras (paciente, id);
"""


def create_app(caminho_db: str | None = None) -> Flask:
    carregar_env()
    app = Flask(__name__)
    app.config["DB"] = caminho_db or os.getenv("CARDIOIA_DB", str(PASTA / "cardioia.db"))
    app.config["API_KEY"] = os.getenv("CARDIOIA_API_KEY", CHAVE_PADRAO_DEV)
    app.json.ensure_ascii = False  # acentos legíveis nas respostas

    def db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DB"])
            g.db.row_factory = sqlite3.Row
        return g.db

    @app.teardown_appcontext
    def fechar_db(_exc):
        conexao = g.pop("db", None)
        if conexao is not None:
            conexao.close()

    with app.app_context():
        db().executescript(ESQUEMA)

    def exige_chave(f):
        @wraps(f)
        def interno(*args, **kwargs):
            if request.headers.get("X-API-Key") != app.config["API_KEY"]:
                return jsonify(erro="não autorizado: envie o cabeçalho X-API-Key"), 401
            return f(*args, **kwargs)
        return interno

    def linha_para_dict(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["motivos"] = json.loads(d["motivos"])
        return d

    @app.get("/api/v1/saude")
    def saude():
        return jsonify(status="ok", versao="1.0")

    @app.post("/api/v1/vitais")
    @exige_chave
    def receber_vitais():
        dados = request.get_json(silent=True)
        if not isinstance(dados, dict):
            return jsonify(erro="corpo precisa ser um JSON"), 400
        erros = risco.validar_amostra(dados)
        if erros:
            return jsonify(erro="amostra inválida", detalhes=erros), 422

        av = risco.avaliar_risco(dados)
        try:
            cur = db().execute(
                "INSERT INTO amostras (paciente, seq, ts, up, bpm, temp, umid, sem_mov, origem,"
                " nivel, motivos, recebido) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (dados["id"], dados.get("seq"), dados.get("ts"), dados.get("up"), dados["bpm"],
                 dados["temp"], dados.get("umid"), dados["semMov"], dados.get("origem", "api"),
                 av.nivel, json.dumps(av.motivos, ensure_ascii=False), int(time.time())),
            )
            db().commit()
        except sqlite3.IntegrityError:
            return jsonify(mensagem="amostra já recebida antes (duplicada ignorada)",
                           avaliacao=av.to_dict()), 200

        # O e-mail é disparado depois de gravar: se o SMTP falhar, o dado não se perde.
        try:
            email = notificador.notificar(dados, av.to_dict())
        except OSError as e:
            email = {"enviado": False, "motivo": f"falha no envio: {e}"}
        return jsonify(id=cur.lastrowid, avaliacao=av.to_dict(), email=email), 201

    @app.get("/api/v1/vitais")
    @exige_chave
    def listar_vitais():
        limite = min(request.args.get("limite", 20, type=int), 500)
        paciente = request.args.get("paciente")
        sql, args = "SELECT * FROM amostras", []
        if paciente:
            sql += " WHERE paciente = ?"
            args.append(paciente)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limite)
        return jsonify([linha_para_dict(r) for r in db().execute(sql, args)])

    @app.get("/api/v1/vitais/<int:amostra_id>")
    @exige_chave
    def obter_vitais(amostra_id: int):
        r = db().execute("SELECT * FROM amostras WHERE id = ?", (amostra_id,)).fetchone()
        if r is None:
            return jsonify(erro="amostra não encontrada"), 404
        return jsonify(linha_para_dict(r))

    @app.get("/api/v1/alertas")
    @exige_chave
    def listar_alertas():
        paciente = request.args.get("paciente")
        sql = "SELECT * FROM amostras WHERE nivel IN ('alerta','critico')"
        args = []
        if paciente:
            sql += " AND paciente = ?"
            args.append(paciente)
        sql += " ORDER BY id DESC LIMIT 100"
        return jsonify([linha_para_dict(r) for r in db().execute(sql, args)])

    @app.get("/api/v1/pacientes/<paciente>/resumo")
    @exige_chave
    def resumo(paciente: str):
        r = db().execute(
            "SELECT COUNT(*) total, ROUND(AVG(NULLIF(bpm,0)),1) bpm_medio, MAX(bpm) bpm_max,"
            " ROUND(MAX(temp),1) temp_max,"
            " SUM(nivel IN ('alerta','critico')) alertas, SUM(nivel = 'critico') criticos"
            " FROM amostras WHERE paciente = ?", (paciente,)).fetchone()
        if r["total"] == 0:
            return jsonify(erro="paciente sem amostras"), 404
        return jsonify(paciente=paciente, **dict(r))

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5000, debug=False)
