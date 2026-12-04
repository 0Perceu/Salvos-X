"""Pastas por TIPO de conteúdo, decididas por regras simples (sem IA)."""
from __future__ import annotations

import json
import re
import sqlite3
from urllib.parse import urlparse

from . import db

# nome, descrição, cor
TIPOS = [
    ("Vídeos", "Tweets com vídeo ou link de YouTube/Vimeo/TikTok", "#e0245e"),
    ("Imagens", "Tweets com fotos", "#17bf63"),
    ("GIFs", "Tweets com GIF animado", "#f45d22"),
    ("Threads", "Sequências do mesmo autor", "#794bc4"),
    ("Artigos e links", "Tweets que apontam para um site externo", "#1d9bf0"),
    ("Código", "Repositórios, gists e trechos de código", "#ffad1f"),
    ("Citações", "Tweets que citam outro tweet", "#657786"),
    ("Só texto", "Sem mídia nem link", "#8899a6"),
]

SITES_VIDEO = ("youtube.com", "youtu.be", "vimeo.com", "tiktok.com", "twitch.tv")
SITES_CODIGO = ("github.com", "gitlab.com", "gist.github.com", "bitbucket.org", "huggingface.co",
                "codepen.io", "codesandbox.io", "replit.com", "npmjs.com", "pypi.org", "stackoverflow.com")
PADRAO_CODIGO = re.compile(r"```|\bdef \w+\(|\bfunction \w*\(|=>|\bimport \w+|console\.log|\bSELECT\b.+\bFROM\b|</\w+>")


def _dominio(url: str) -> str:
    d = urlparse(url).netloc.lower()
    return d[4:] if d.startswith("www.") else d


def tipos_do_tweet(t: sqlite3.Row | dict) -> list[str]:
    midias = json.loads(t["midias"]) if isinstance(t["midias"], str) else t["midias"]
    links = json.loads(t["links"]) if isinstance(t["links"], str) else t["links"]
    dominios = [_dominio(l) for l in links]
    tipos = set()
    kinds = {m.get("tipo") for m in midias}
    if "video" in kinds or any(d.endswith(SITES_VIDEO) for d in dominios):
        tipos.add("Vídeos")
    if "imagem" in kinds:
        tipos.add("Imagens")
    if "gif" in kinds:
        tipos.add("GIFs")
    if t["eh_thread"]:
        tipos.add("Threads")
    if any(d.endswith(SITES_CODIGO) for d in dominios) or PADRAO_CODIGO.search(t["texto"] or ""):
        tipos.add("Código")
    externos = [d for d in dominios if d and not d.endswith(("x.com", "twitter.com", "t.co") + SITES_VIDEO)]
    if externos:
        tipos.add("Artigos e links")
    if t["citado"]:
        tipos.add("Citações")
    if not tipos:
        tipos.add("Só texto")
    return sorted(tipos)


def preparar(con: sqlite3.Connection) -> dict[str, int]:
    return {nome: db.garantir_categoria(con, nome, "tipo", desc, cor) for nome, desc, cor in TIPOS}


def aplicar(con: sqlite3.Connection, ids: list[str] | None = None) -> int:
    """Recalcula as pastas de tipo. Sem ids, recalcula tudo."""
    mapa = preparar(con)
    if ids is None:
        linhas = con.execute("SELECT * FROM tweets").fetchall()
    else:
        linhas = [r for i in ids if (r := con.execute("SELECT * FROM tweets WHERE id = ?", (i,)).fetchone())]
    for t in linhas:
        con.execute(
            "DELETE FROM tweet_categorias WHERE tweet_id = ? AND origem = 'regra'", (t["id"],)
        )
        for nome in tipos_do_tweet(t):
            db.atribuir(con, t["id"], mapa[nome], "regra")
    con.commit()
    return len(linhas)
