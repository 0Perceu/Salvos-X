"""Banco SQLite local: tweets, pastas, mídias, estado da coleta e busca de texto (FTS5)."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = Path(os.environ.get("SALVOS_DADOS") or RAIZ / "dados")
CAMINHO_DB = DADOS / "salvos.db"
PASTA_MIDIAS = DADOS / "midias"
PASTA_BRUTOS = DADOS / "backup-bruto"
PERFIL_NAVEGADOR = DADOS / "navegador"
ARQUIVO_STATUS = DADOS / "coleta-status.json"
ARQUIVO_PARAR = DADOS / "coleta-parar"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS tweets (
    id            TEXT PRIMARY KEY,
    url           TEXT NOT NULL,
    autor_id      TEXT,
    autor_handle  TEXT,
    autor_nome    TEXT,
    autor_avatar  TEXT,
    texto         TEXT NOT NULL DEFAULT '',
    extra         TEXT NOT NULL DEFAULT '',     -- título/descrição do card do link e textos alternativos das imagens
    criado_em     TEXT,            -- ISO 8601 (UTC)
    idioma        TEXT,
    curtidas      INTEGER,
    retweets      INTEGER,
    respostas     INTEGER,
    visualizacoes INTEGER,
    links         TEXT NOT NULL DEFAULT '[]',
    midias        TEXT NOT NULL DEFAULT '[]',
    citado        TEXT,
    card          TEXT,            -- JSON {titulo, descricao, dominio, imagem, url}
    conversa_id   TEXT,
    resposta_a    TEXT,
    eh_thread     INTEGER NOT NULL DEFAULT 0,
    ordem_salvo   TEXT,            -- sortIndex do X: maior = salvo mais recente
    fonte         TEXT NOT NULL,   -- 'graphql' (completo) ou 'dom' (lido da tela, coletas antigas)
    bruto         TEXT,
    importado_em  TEXT NOT NULL DEFAULT (datetime('now')),
    visto_em      TEXT,            -- última vez que apareceu nos Salvos do X
    indisponivel_em TEXT,          -- o X passou a dizer que o tweet foi apagado ou ficou privado
    removido_em   TEXT,            -- sumiu dos seus Salvos (você tirou ou o tweet foi apagado)
    classificado_em TEXT
);

CREATE TABLE IF NOT EXISTS categorias (
    id        INTEGER PRIMARY KEY,
    nome      TEXT NOT NULL,
    grupo     TEXT NOT NULL CHECK (grupo IN ('tipo', 'tema')),
    descricao TEXT NOT NULL DEFAULT '',
    cor       TEXT,
    UNIQUE (nome, grupo)
);

CREATE TABLE IF NOT EXISTS tweet_categorias (
    tweet_id     TEXT NOT NULL REFERENCES tweets(id) ON DELETE CASCADE,
    categoria_id INTEGER NOT NULL REFERENCES categorias(id) ON DELETE CASCADE,
    origem       TEXT NOT NULL CHECK (origem IN ('regra', 'ia', 'manual')),
    PRIMARY KEY (tweet_id, categoria_id)
);

CREATE TABLE IF NOT EXISTS categorias_rejeitadas (
    tweet_id     TEXT NOT NULL,
    categoria_id INTEGER NOT NULL,
    PRIMARY KEY (tweet_id, categoria_id)
);

CREATE TABLE IF NOT EXISTS midias_locais (
    tweet_id     TEXT NOT NULL,
    indice       INTEGER NOT NULL,
    url_remota   TEXT NOT NULL,
    arquivo      TEXT,
    erro         TEXT,
    PRIMARY KEY (tweet_id, indice)
);

-- Notas suas em cada salvo (aparecem na busca também).
CREATE TABLE IF NOT EXISTS notas (
    tweet_id   TEXT PRIMARY KEY,
    texto      TEXT NOT NULL,
    editado_em TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Estado da coleta: cursor do ponto mais fundo alcançado, se já chegou ao fim etc.
CREATE TABLE IF NOT EXISTS estado (
    chave TEXT PRIMARY KEY,
    valor TEXT
);

CREATE TABLE IF NOT EXISTS coletas (
    id          INTEGER PRIMARY KEY,
    modo        TEXT,
    inicio      TEXT NOT NULL DEFAULT (datetime('now')),
    fim         TEXT,
    paginas     INTEGER DEFAULT 0,
    novos       INTEGER DEFAULT 0,
    vistos      INTEGER DEFAULT 0,
    resultado   TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS tweets_fts USING fts5(
    tweet_id UNINDEXED, texto, autor, links, citado, extra,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE INDEX IF NOT EXISTS idx_tweets_autor ON tweets(autor_handle);
CREATE INDEX IF NOT EXISTS idx_tweets_criado ON tweets(criado_em);
CREATE INDEX IF NOT EXISTS idx_tc_cat ON tweet_categorias(categoria_id);
"""


def conectar(caminho: Path | str | None = None) -> sqlite3.Connection:
    caminho = Path(caminho or CAMINHO_DB)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(caminho, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(ESQUEMA)
    return con


def ler_estado(con: sqlite3.Connection, chave: str, padrao=None):
    r = con.execute("SELECT valor FROM estado WHERE chave = ?", (chave,)).fetchone()
    return json.loads(r["valor"]) if r and r["valor"] is not None else padrao


def gravar_estado(con: sqlite3.Connection, chave: str, valor) -> None:
    con.execute("INSERT INTO estado (chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor",
                (chave, json.dumps(valor, ensure_ascii=False)))


def atualizar_fts(con: sqlite3.Connection, tweet_id: str) -> None:
    con.execute("DELETE FROM tweets_fts WHERE tweet_id = ?", (tweet_id,))
    t = con.execute("SELECT * FROM tweets WHERE id = ?", (tweet_id,)).fetchone()
    if not t:
        return
    citado = json.loads(t["citado"]) if t["citado"] else None
    texto_citado = ""
    if citado:
        texto_citado = (f"{citado.get('autor_handle', '')} {citado.get('autor_nome', '')} "
                        f"{citado.get('texto', '')} {citado.get('extra', '')}")
    nota = con.execute("SELECT texto FROM notas WHERE tweet_id = ?", (tweet_id,)).fetchone()
    con.execute(
        "INSERT INTO tweets_fts (tweet_id, texto, autor, links, citado, extra) VALUES (?, ?, ?, ?, ?, ?)",
        (
            tweet_id,
            t["texto"],
            f"{t['autor_handle'] or ''} {t['autor_nome'] or ''}",
            " ".join(json.loads(t["links"])),
            texto_citado,
            f"{t['extra'] or ''} {nota['texto'] if nota else ''}",
        ),
    )


def garantir_categoria(con: sqlite3.Connection, nome: str, grupo: str, descricao: str = "", cor: str | None = None) -> int:
    con.execute(
        "INSERT INTO categorias (nome, grupo, descricao, cor) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(nome, grupo) DO UPDATE SET descricao = CASE WHEN excluded.descricao != '' "
        "THEN excluded.descricao ELSE categorias.descricao END, cor = COALESCE(excluded.cor, categorias.cor)",
        (nome, grupo, descricao, cor),
    )
    return con.execute("SELECT id FROM categorias WHERE nome = ? AND grupo = ?", (nome, grupo)).fetchone()["id"]


def atribuir(con: sqlite3.Connection, tweet_id: str, categoria_id: int, origem: str) -> None:
    if origem != "manual":
        rejeitada = con.execute(
            "SELECT 1 FROM categorias_rejeitadas WHERE tweet_id = ? AND categoria_id = ?", (tweet_id, categoria_id)
        ).fetchone()
        if rejeitada:
            return
        con.execute(
            "INSERT OR IGNORE INTO tweet_categorias (tweet_id, categoria_id, origem) VALUES (?, ?, ?)",
            (tweet_id, categoria_id, origem),
        )
    else:
        con.execute("DELETE FROM categorias_rejeitadas WHERE tweet_id = ? AND categoria_id = ?", (tweet_id, categoria_id))
        con.execute(
            "INSERT INTO tweet_categorias (tweet_id, categoria_id, origem) VALUES (?, ?, 'manual') "
            "ON CONFLICT(tweet_id, categoria_id) DO UPDATE SET origem = 'manual'",
            (tweet_id, categoria_id),
        )
