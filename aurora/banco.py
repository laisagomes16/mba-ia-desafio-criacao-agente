"""Dados do condomínio em SQLite: as regras que valem no instante da gravação."""

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from . import config

ESQUEMA = """
CREATE TABLE IF NOT EXISTS apartamentos (
    numero  TEXT PRIMARY KEY,
    morador TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS areas (
    id   TEXT PRIMARY KEY,
    nome TEXT NOT NULL,
    taxa REAL NOT NULL
);

-- Cancelar não apaga a linha: o código continua ocupado para sempre.
CREATE TABLE IF NOT EXISTS reservas (
    codigo      TEXT PRIMARY KEY,
    apartamento TEXT NOT NULL REFERENCES apartamentos (numero),
    area        TEXT NOT NULL REFERENCES areas (id),
    data        TEXT NOT NULL CHECK (data IS date(data)),
    cancelada   INTEGER NOT NULL DEFAULT 0 CHECK (cancelada IN (0, 1))
);

-- Garantia 5: no máximo uma reserva ativa por área e data.
CREATE UNIQUE INDEX IF NOT EXISTS uma_reserva_ativa_por_area_e_data
    ON reservas (area, data) WHERE cancelada = 0;

CREATE TABLE IF NOT EXISTS visitantes (
    id          INTEGER PRIMARY KEY,
    apartamento TEXT NOT NULL REFERENCES apartamentos (numero),
    nome        TEXT NOT NULL COLLATE NOCASE,
    data        TEXT NOT NULL CHECK (data IS date(data)),
    UNIQUE (apartamento, nome, data)
);
"""


class DataOcupada(Exception):
    """Já existe reserva ativa para a área na data."""


@contextmanager
def _transacao() -> Iterator[sqlite3.Connection]:
    """Uma conexão por operação; BEGIN IMMEDIATE serializa quem grava."""
    config.VAR.mkdir(exist_ok=True)
    con = sqlite3.connect(config.BANCO_CONDOMINIO, timeout=30, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
    finally:
        con.close()


def _ler_json(nome: str) -> list[dict]:
    return json.loads((config.DADOS / nome).read_text(encoding="utf-8"))


def _criar_tabelas(con: sqlite3.Connection) -> None:
    # executescript() encerraria a transação em curso.
    for comando in ESQUEMA.split(";"):
        con.execute(comando)


def _carregar_dados_iniciais(con: sqlite3.Connection) -> None:
    for tabela in ("visitantes", "reservas", "areas", "apartamentos"):
        con.execute(f"DELETE FROM {tabela}")
    con.executemany(
        "INSERT INTO apartamentos (numero, morador) VALUES (:numero, :morador)",
        _ler_json("apartamentos.json"),
    )
    con.executemany(
        "INSERT INTO areas (id, nome, taxa) VALUES (:id, :nome, :taxa)",
        _ler_json("areas.json"),
    )
    con.executemany(
        "INSERT INTO reservas (codigo, apartamento, area, data)"
        " VALUES (:codigo, :apartamento, :area, :data)",
        _ler_json("reservas.json"),
    )
    con.executemany(
        "INSERT INTO visitantes (apartamento, nome, data) VALUES (:apartamento, :nome, :data)",
        _ler_json("visitantes.json"),
    )


def restaurar() -> None:
    """Volta o condomínio ao estado dos arquivos de dados/."""
    with _transacao() as con:
        _criar_tabelas(con)
        _carregar_dados_iniciais(con)


def preparar() -> None:
    """Cria e popula o banco só se ele ainda estiver vazio; nunca desfaz mudanças."""
    with _transacao() as con:
        _criar_tabelas(con)
        if con.execute("SELECT 1 FROM apartamentos").fetchone() is None:
            _carregar_dados_iniciais(con)


def apartamento_existe(numero: str) -> bool:
    with _transacao() as con:
        linha = con.execute("SELECT 1 FROM apartamentos WHERE numero = ?", (numero,)).fetchone()
    return linha is not None


def listar_areas() -> list[dict]:
    with _transacao() as con:
        return [dict(r) for r in con.execute("SELECT id, nome, taxa FROM areas ORDER BY id")]


def listar_reservas(apartamento: str) -> list[dict]:
    with _transacao() as con:
        linhas = con.execute(
            "SELECT codigo, area, data FROM reservas"
            " WHERE apartamento = ? AND cancelada = 0 ORDER BY data, area",
            (apartamento,),
        )
        return [dict(r) for r in linhas]


def data_livre(area: str, data: str) -> bool:
    with _transacao() as con:
        linha = con.execute(
            "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND cancelada = 0", (area, data)
        ).fetchone()
    return linha is None


def criar_reserva(apartamento: str, area: str, data: str) -> str:
    """Grava a reserva e devolve o código; levanta DataOcupada se outra chegou antes.

    Não há conferência prévia aqui: quem decide é o índice único, no INSERT.
    """
    while True:
        codigo = f"RSV-{secrets.token_hex(4).upper()}"
        try:
            with _transacao() as con:
                con.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (?, ?, ?, ?)",
                    (codigo, apartamento, area, data),
                )
            return codigo
        except sqlite3.IntegrityError as erro:
            if erro.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_UNIQUE:
                raise DataOcupada from erro
            if erro.sqlite_errorcode != sqlite3.SQLITE_CONSTRAINT_PRIMARYKEY:
                raise
            # Código repetido (inclusive de reserva cancelada): sorteia outro.


def cancelar_reserva(apartamento: str, area: str, data: str) -> str | None:
    """Cancela a reserva se ela for do apartamento; devolve o código ou None."""
    with _transacao() as con:
        linha = con.execute(
            "UPDATE reservas SET cancelada = 1"
            " WHERE apartamento = ? AND area = ? AND data = ? AND cancelada = 0"
            " RETURNING codigo",
            (apartamento, area, data),
        ).fetchone()
    return linha["codigo"] if linha else None


def listar_visitantes(apartamento: str) -> list[dict]:
    with _transacao() as con:
        linhas = con.execute(
            "SELECT nome, data FROM visitantes WHERE apartamento = ? ORDER BY data, nome",
            (apartamento,),
        )
        return [dict(r) for r in linhas]


def visitante_autorizado(apartamento: str, nome: str, data: str) -> bool:
    with _transacao() as con:
        linha = con.execute(
            "SELECT 1 FROM visitantes WHERE apartamento = ? AND nome = ? AND data = ?",
            (apartamento, nome, data),
        ).fetchone()
    return linha is not None


def autorizar_visitante(apartamento: str, nome: str, data: str) -> None:
    with _transacao() as con:
        con.execute(
            "INSERT INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?)"
            " ON CONFLICT (apartamento, nome, data) DO NOTHING",
            (apartamento, nome, data),
        )
