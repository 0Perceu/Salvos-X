"""Baixa imagens e vídeos para dados/midias, para não perder nada se o tweet for apagado."""
from __future__ import annotations

import json
import sqlite3
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from . import db

AGENTE = "Mozilla/5.0 (salvos-x)"


def _melhor_url(m: dict) -> str | None:
    if m.get("video_url"):
        return m["video_url"]
    url = m.get("url")
    if url and "pbs.twimg.com/media" in url and "name=" not in url:
        base, _, ext = url.rpartition(".")
        return f"{base}?format={ext}&name=orig" if "/" not in ext else url
    return url


def _extensao(url: str) -> str:
    caminho = urlparse(url).path
    if "format=" in url:
        return "." + url.split("format=")[1].split("&")[0]
    suf = Path(caminho).suffix
    return suf if suf else ".bin"


def _baixar(tarefa):
    tweet_id, indice, url, destino = tarefa
    try:
        req = urllib.request.Request(url, headers={"User-Agent": AGENTE})
        with urllib.request.urlopen(req, timeout=60) as r, open(destino, "wb") as f:
            while bloco := r.read(1 << 16):
                f.write(bloco)
        return tweet_id, indice, url, destino.name, None
    except Exception as e:
        destino.unlink(missing_ok=True)
        return tweet_id, indice, url, None, str(e)[:300]


def baixar_pendentes(con: sqlite3.Connection, paralelo: int = 6, tentar_erros: bool = False, progresso=None) -> dict:
    db.PASTA_MIDIAS.mkdir(parents=True, exist_ok=True)
    tarefas = []
    for t in con.execute("SELECT id, midias, citado FROM tweets"):
        midias = json.loads(t["midias"])
        if t["citado"]:
            midias += json.loads(t["citado"]).get("midias") or []
        for i, m in enumerate(midias):
            url = _melhor_url(m)
            if not url:
                continue
            feito = con.execute(
                "SELECT arquivo, erro FROM midias_locais WHERE tweet_id = ? AND indice = ?", (t["id"], i)
            ).fetchone()
            if feito and (feito["arquivo"] or not tentar_erros):
                continue
            tarefas.append((t["id"], i, url, db.PASTA_MIDIAS / f"{t['id']}_{i}{_extensao(url)}"))

    ok = falhas = 0
    with ThreadPoolExecutor(paralelo) as ex:
        for n, (tid, i, url, arquivo, erro) in enumerate(ex.map(_baixar, tarefas), 1):
            con.execute(
                "INSERT OR REPLACE INTO midias_locais (tweet_id, indice, url_remota, arquivo, erro) VALUES (?,?,?,?,?)",
                (tid, i, url, arquivo, erro),
            )
            ok += bool(arquivo)
            falhas += bool(erro)
            if n % 25 == 0:
                con.commit()
                (progresso or (lambda a, b: print(f"  {a}/{b} mídias…")))(n, len(tarefas))
    con.commit()
    return {"baixadas": ok, "falhas": falhas, "total": len(tarefas)}
