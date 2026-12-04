"""App web local: http://localhost:8765"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from datetime import date

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db, normalizar, regras

ESTATICO = db.RAIZ / "app" / "static"
ARQUIVO_CATEGORIAS = db.RAIZ / "categorias.json"
PASTA_ANTIGOS = db.RAIZ / "importar-antigos"


def _editar_arquivo_temas(funcao) -> None:
    try:
        dados = json.loads(ARQUIVO_CATEGORIAS.read_text(encoding="utf-8"))
        dados["temas"] = funcao(dados["temas"])
        ARQUIVO_CATEGORIAS.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
    except (OSError, KeyError, ValueError):
        pass


def importar_antigos(con) -> int:
    """Na primeira vez, traz as coletas e os temas da versão anterior (pasta importar-antigos/)."""
    if db.ler_estado(con, "antigos_importados") or not PASTA_ANTIGOS.exists():
        return 0
    from . import classificar
    n = 0
    for arq in sorted(PASTA_ANTIGOS.glob("salvos-x-*.json")):
        r = normalizar.importar_arquivo(con, arq)
        regras.aplicar(con, r["ids"])
        n += r["novo"]
    for arq in sorted(PASTA_ANTIGOS.glob("temas-*.json")):
        try:
            classificar.importar_classificacao(con, arq)
        except Exception as e:
            print(f"aviso: não consegui aplicar {arq.name}: {e}")
    db.gravar_estado(con, "antigos_importados", True)
    con.commit()
    return n


def _processo_vivo(pid: int | None) -> bool:
    if not pid:
        return False
    if os.name == "nt":
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def criar_app(caminho_db=None) -> FastAPI:
    con = db.conectar(caminho_db)
    db.PASTA_MIDIAS.mkdir(parents=True, exist_ok=True)
    regras.preparar(con)
    try:
        from . import classificar
        classificar.sincronizar_temas(con)
    except Exception:
        pass
    importar_antigos(con)
    app = FastAPI(title="Salvos do X")
    app.mount("/midias", StaticFiles(directory=db.PASTA_MIDIAS), name="midias")
    app.mount("/static", StaticFiles(directory=ESTATICO), name="static")
    processo = {"p": None}

    @app.get("/")
    def inicio():
        return FileResponse(ESTATICO / "index.html", headers={"Cache-Control": "no-store"})

    # ---------- coleta ----------
    def ler_status() -> dict:
        try:
            s = json.loads(db.ARQUIVO_STATUS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"rodando": False, "mensagem": ""}
        p = processo["p"]
        vivo = (p.poll() is None) if p and p.pid == s.get("pid") else _processo_vivo(s.get("pid"))
        if s.get("rodando") and not vivo:
            s.update(rodando=False, mensagem=s.get("mensagem") or "A coleta foi interrompida.", interrompida=True)
        return s

    @app.get("/api/coleta")
    def coleta_estado():
        s = ler_status()
        s["ja_sincronizou"] = db.ler_estado(con, "ja_sincronizou", False)
        s["fim_alcancado"] = db.ler_estado(con, "fim_alcancado", False)
        s["ultima_sincronizacao"] = db.ler_estado(con, "ultima_sincronizacao")
        s["tem_token"] = bool(db.ler_estado(con, "auth_token"))
        return s

    @app.post("/api/coleta/iniciar")
    def coleta_iniciar(dados: dict = Body(default={})):
        if ler_status().get("rodando"):
            return {"ok": True, "ja_rodando": True}
        modo = dados.get("modo") if dados.get("modo") in ("sincronizar", "completo") else "sincronizar"
        db.ARQUIVO_PARAR.unlink(missing_ok=True)
        cmd = [sys.executable, str(db.RAIZ / "salvos.py"), "sincronizar", "--modo", modo]
        if dados.get("sem_midias"):
            cmd.append("--sem-midias")
        log = open(db.DADOS / "coleta.log", "a", encoding="utf-8")
        processo["p"] = subprocess.Popen(cmd, cwd=db.RAIZ, stdout=log, stderr=subprocess.STDOUT,
                                         env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        db.ARQUIVO_STATUS.write_text(json.dumps({"rodando": True, "pid": processo["p"].pid, "fase": "abrindo",
                                                 "mensagem": "Abrindo o navegador…", "vistos": 0, "novos": 0}),
                                     encoding="utf-8")
        return {"ok": True}

    @app.post("/api/coleta/parar")
    def coleta_parar():
        db.ARQUIVO_PARAR.write_text("parar", encoding="utf-8")
        return {"ok": True}

    @app.post("/api/coleta/token")
    def coleta_token(dados: dict = Body(...)):
        token = re.sub(r"[^0-9a-fA-F]", "", dados.get("token") or "")
        if token and len(token) < 20:
            raise HTTPException(400, "Esse código parece incompleto.")
        db.gravar_estado(con, "auth_token", token or None)
        con.commit()
        return {"ok": True}

    # ---------- pastas e resumo ----------
    @app.get("/api/pastas")
    def pastas():
        linhas = con.execute(
            "SELECT c.id, c.nome, c.grupo, c.descricao, c.cor, COUNT(tc.tweet_id) AS total "
            "FROM categorias c LEFT JOIN tweet_categorias tc ON tc.categoria_id = c.id "
            "GROUP BY c.id ORDER BY c.grupo, total DESC, c.nome"
        ).fetchall()
        um = lambda sql: con.execute(sql).fetchone()[0]
        return {
            "total": um("SELECT COUNT(*) FROM tweets"),
            "sem_tema": um("SELECT COUNT(*) FROM tweets t WHERE NOT EXISTS (SELECT 1 FROM tweet_categorias tc "
                           "JOIN categorias c ON c.id = tc.categoria_id WHERE tc.tweet_id = t.id AND c.grupo = 'tema')"),
            "so_aqui": um("SELECT COUNT(*) FROM tweets WHERE indisponivel_em IS NOT NULL OR removido_em IS NOT NULL"),
            "com_nota": um("SELECT COUNT(*) FROM notas"),
            "pastas": [dict(r) for r in linhas],
        }

    @app.get("/api/resumo")
    def resumo():
        anos = [dict(r) for r in con.execute(
            "SELECT substr(criado_em, 1, 4) AS ano, COUNT(*) AS total FROM tweets WHERE criado_em IS NOT NULL "
            "GROUP BY ano ORDER BY ano")]
        autores = [dict(r) for r in con.execute(
            "SELECT autor_handle AS handle, MAX(autor_nome) AS nome, MAX(autor_avatar) AS avatar, COUNT(*) AS total "
            "FROM tweets WHERE autor_handle IS NOT NULL GROUP BY autor_handle ORDER BY total DESC LIMIT 12")]
        midias = con.execute("SELECT COUNT(*), COUNT(arquivo) FROM midias_locais").fetchone()
        return {"anos": anos, "autores": autores, "midias_total": midias[0], "midias_guardadas": midias[1]}

    @app.get("/api/autores")
    def autores(limite: int = 500):
        return [dict(r) for r in con.execute(
            "SELECT autor_handle AS handle, MAX(autor_nome) AS nome, COUNT(*) AS total FROM tweets "
            "WHERE autor_handle IS NOT NULL GROUP BY autor_handle ORDER BY total DESC, handle LIMIT ?", (limite,))]

    # ---------- busca ----------
    def _consulta_fts(q: str) -> tuple[str, str]:
        """Devolve (termos que precisam aparecer, termos excluídos com -palavra)."""
        positivos, negativos = [], []
        for p in re.findall(r'-?"[^"]+"|\S+', q):
            negar = p.startswith("-") and len(p) > 1
            p = p[1:] if negar else p
            if p.startswith('"'):
                termo = p
            else:
                limpo = re.sub(r"[^\w@#.-]", "", p, flags=re.UNICODE).strip(".-")
                if not limpo:
                    continue
                termo = f'"{limpo}"*'
            (negativos if negar else positivos).append(termo)
        return " ".join(positivos), " OR ".join(negativos)

    def _filtros(q, pasta, especial, autor, de, ate, midia):
        where, params, rank = [], [], None
        if q.strip():
            pos, neg = _consulta_fts(q)
            if pos:
                where.append("t.id IN (SELECT tweet_id FROM tweets_fts WHERE tweets_fts MATCH ?)")
                params.append(pos)
                rank = pos
            if neg:
                where.append("t.id NOT IN (SELECT tweet_id FROM tweets_fts WHERE tweets_fts MATCH ?)")
                params.append(neg)
        for p in pasta:
            where.append("t.id IN (SELECT tweet_id FROM tweet_categorias WHERE categoria_id = ?)")
            params.append(p)
        if especial == "sem_tema":
            where.append("NOT EXISTS (SELECT 1 FROM tweet_categorias tc JOIN categorias c ON c.id = tc.categoria_id "
                         "WHERE tc.tweet_id = t.id AND c.grupo = 'tema')")
        elif especial == "so_aqui":
            where.append("(t.indisponivel_em IS NOT NULL OR t.removido_em IS NOT NULL)")
        elif especial == "com_nota":
            where.append("t.id IN (SELECT tweet_id FROM notas)")
        if autor:
            where.append("t.autor_handle = ?")
            params.append(autor.lstrip("@"))
        if de:
            where.append("t.criado_em >= ?")
            params.append(de)
        if ate:
            where.append("t.criado_em < date(?, '+1 day')")
            params.append(ate)
        if midia == "com":
            where.append("t.midias != '[]'")
        return ("WHERE " + " AND ".join(where)) if where else "", params, rank

    ORDENS = {
        "salvo": "CAST(t.ordem_salvo AS INTEGER) DESC, t.importado_em DESC",
        "salvo_antigo": "t.ordem_salvo IS NULL, CAST(t.ordem_salvo AS INTEGER) ASC",
        "recentes": "t.criado_em DESC",
        "antigos": "t.criado_em ASC",
        "curtidas": "COALESCE(t.curtidas, 0) DESC",
        "aleatorio": "random()",
    }

    @app.get("/api/tweets")
    def tweets(q: str = "", pasta: list[int] = Query(default=[]), especial: str = "", autor: str = "", de: str = "",
               ate: str = "", midia: str = "", ordem: str = "salvo", pagina: int = 1, por_pagina: int = 40):
        sql_where, params, rank = _filtros(q, pasta, especial, autor, de, ate, midia)
        total = con.execute(f"SELECT COUNT(*) FROM tweets t {sql_where}", params).fetchone()[0]
        por_pagina = max(1, min(por_pagina, 200))
        ordem_sql = ORDENS.get(ordem, ORDENS["salvo"])
        extra = []
        if ordem == "relevancia" and rank:
            ordem_sql = "(SELECT bm25(tweets_fts, 0, 10, 4, 1, 3, 2) FROM tweets_fts WHERE tweets_fts MATCH ? " \
                        "AND tweet_id = t.id) ASC"
            extra = [rank]
        elif ordem == "relevancia":
            ordem_sql = ORDENS["salvo"]
        linhas = con.execute(
            f"SELECT t.* FROM tweets t {sql_where} ORDER BY {ordem_sql} LIMIT ? OFFSET ?",
            params + extra + [por_pagina, (max(pagina, 1) - 1) * por_pagina],
        ).fetchall()
        return {"total": total, "pagina": pagina, "itens": [_montar(r) for r in linhas]}

    @app.get("/api/redescobrir")
    def redescobrir():
        hoje = date.today()
        neste_dia = con.execute(
            "SELECT * FROM tweets WHERE substr(criado_em, 6, 5) = ? AND substr(criado_em, 1, 4) < ? "
            "ORDER BY criado_em DESC LIMIT 6", (hoje.strftime("%m-%d"), str(hoje.year))).fetchall()
        # Sorteio puxado para os salvos mais antigos (metade mais antiga da lista).
        total = con.execute("SELECT COUNT(*) FROM tweets").fetchone()[0]
        sorteio = con.execute(
            "SELECT * FROM (SELECT * FROM tweets ORDER BY CAST(ordem_salvo AS INTEGER) ASC LIMIT ?) "
            "ORDER BY random() LIMIT 3", (max(total // 2, 3),)).fetchall()
        return {"neste_dia": [_montar(r) for r in neste_dia], "sorteio": [_montar(r) for r in sorteio]}

    def _montar(t) -> dict:
        locais = {r["indice"]: r["arquivo"] for r in con.execute(
            "SELECT indice, arquivo FROM midias_locais WHERE tweet_id = ? AND arquivo IS NOT NULL", (t["id"],))}
        midias = json.loads(t["midias"])
        for i, m in enumerate(midias):
            if i in locais:
                m["local"] = f"/midias/{locais[i]}"
        citado = json.loads(t["citado"]) if t["citado"] else None
        if citado:
            for j, m in enumerate(citado.get("midias") or [], start=len(midias)):
                if j in locais:
                    m["local"] = f"/midias/{locais[j]}"
        cats = [dict(r) for r in con.execute(
            "SELECT c.id, c.nome, c.grupo, c.cor, tc.origem FROM tweet_categorias tc JOIN categorias c "
            "ON c.id = tc.categoria_id WHERE tc.tweet_id = ? ORDER BY c.grupo DESC, c.nome", (t["id"],))]
        nota = con.execute("SELECT texto FROM notas WHERE tweet_id = ?", (t["id"],)).fetchone()
        return {
            "id": t["id"], "url": t["url"], "autor_handle": t["autor_handle"], "autor_nome": t["autor_nome"],
            "autor_avatar": t["autor_avatar"], "texto": t["texto"], "criado_em": t["criado_em"],
            "curtidas": t["curtidas"], "retweets": t["retweets"], "visualizacoes": t["visualizacoes"],
            "links": json.loads(t["links"]), "midias": midias, "citado": citado, "fonte": t["fonte"],
            "card": json.loads(t["card"]) if t["card"] else None, "categorias": cats,
            "nota": nota["texto"] if nota else "",
            "indisponivel": bool(t["indisponivel_em"]), "removido": bool(t["removido_em"]),
        }

    # ---------- notas e temas ----------
    @app.put("/api/tweets/{tweet_id}/nota")
    def nota(tweet_id: str, dados: dict = Body(...)):
        texto = (dados.get("texto") or "").strip()
        if texto:
            con.execute("INSERT INTO notas (tweet_id, texto) VALUES (?, ?) ON CONFLICT(tweet_id) DO UPDATE SET "
                        "texto = excluded.texto, editado_em = datetime('now')", (tweet_id, texto))
        else:
            con.execute("DELETE FROM notas WHERE tweet_id = ?", (tweet_id,))
        db.atualizar_fts(con, tweet_id)
        con.commit()
        return {"ok": True}

    @app.post("/api/tweets/{tweet_id}/categorias/{categoria_id}")
    def adicionar(tweet_id: str, categoria_id: int):
        if not con.execute("SELECT 1 FROM tweets WHERE id = ?", (tweet_id,)).fetchone():
            raise HTTPException(404, "tweet não encontrado")
        db.atribuir(con, tweet_id, categoria_id, "manual")
        con.commit()
        return {"ok": True}

    @app.delete("/api/tweets/{tweet_id}/categorias/{categoria_id}")
    def remover(tweet_id: str, categoria_id: int):
        con.execute("DELETE FROM tweet_categorias WHERE tweet_id = ? AND categoria_id = ?", (tweet_id, categoria_id))
        con.execute("INSERT OR IGNORE INTO categorias_rejeitadas VALUES (?, ?)", (tweet_id, categoria_id))
        con.commit()
        return {"ok": True}

    @app.post("/api/categorias")
    def criar_categoria(dados: dict = Body(...)):
        nome = (dados.get("nome") or "").strip()
        if not nome:
            raise HTTPException(400, "nome vazio")
        descricao = dados.get("descricao", "")
        cid = db.garantir_categoria(con, nome, "tema", descricao, dados.get("cor") or "#1d9bf0")
        con.commit()
        _editar_arquivo_temas(lambda ts: ts if any(t["nome"] == nome for t in ts)
                              else ts + [{"nome": nome, "descricao": descricao}])
        return {"id": cid}

    @app.patch("/api/categorias/{categoria_id}")
    def renomear(categoria_id: int, dados: dict = Body(...)):
        nome = (dados.get("nome") or "").strip()
        if not nome:
            raise HTTPException(400, "nome vazio")
        antigo = con.execute("SELECT nome FROM categorias WHERE id = ?", (categoria_id,)).fetchone()
        con.execute("UPDATE categorias SET nome = ? WHERE id = ? AND grupo = 'tema'", (nome, categoria_id))
        con.commit()
        if antigo:
            _editar_arquivo_temas(lambda ts: [{**t, "nome": nome} if t["nome"] == antigo["nome"] else t for t in ts])
        return {"ok": True}

    @app.delete("/api/categorias/{categoria_id}")
    def apagar(categoria_id: int):
        antigo = con.execute("SELECT nome FROM categorias WHERE id = ? AND grupo = 'tema'", (categoria_id,)).fetchone()
        con.execute("DELETE FROM categorias WHERE id = ? AND grupo = 'tema'", (categoria_id,))
        con.commit()
        if antigo:
            _editar_arquivo_temas(lambda ts: [t for t in ts if t["nome"] != antigo["nome"]])
        return {"ok": True}

    # ---------- exportar ----------
    @app.get("/api/exportar")
    def exportar(formato: str = "csv", q: str = "", pasta: list[int] = Query(default=[]), especial: str = "",
                 autor: str = "", de: str = "", ate: str = "", midia: str = ""):
        sql_where, params, _ = _filtros(q, pasta, especial, autor, de, ate, midia)
        linhas = [_montar(r) for r in con.execute(
            f"SELECT t.* FROM tweets t {sql_where} ORDER BY {ORDENS['salvo']}", params)]
        hoje = date.today().isoformat()
        if formato == "json":
            return Response(json.dumps(linhas, ensure_ascii=False, indent=1), media_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="salvos-x-{hoje}.json"'})
        if formato == "md":
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for t in linhas:
                    z.writestr(f"salvos-x/{t['id']}.md", _markdown(t))
            return Response(buf.getvalue(), media_type="application/zip",
                            headers={"Content-Disposition": f'attachment; filename="salvos-x-markdown-{hoje}.zip"'})
        saida = io.StringIO()
        w = csv.writer(saida)
        w.writerow(["id", "url", "autor", "nome", "data", "texto", "links", "temas", "nota", "curtidas"])
        for t in linhas:
            w.writerow([t["id"], t["url"], t["autor_handle"], t["autor_nome"], (t["criado_em"] or "")[:10], t["texto"],
                        " ".join(t["links"]), "; ".join(c["nome"] for c in t["categorias"] if c["grupo"] == "tema"),
                        t["nota"], t["curtidas"]])
        return Response("﻿" + saida.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="salvos-x-{hoje}.csv"'})

    def _markdown(t: dict) -> str:
        temas = [c["nome"] for c in t["categorias"] if c["grupo"] == "tema"]
        linhas = ["---", f"autor: \"@{t['autor_handle']}\"", f"data: {(t['criado_em'] or '')[:10]}",
                  f"url: {t['url']}", "tags: [" + ", ".join(json.dumps(x, ensure_ascii=False) for x in temas) + "]",
                  "---", "", t["texto"], ""]
        if t["card"]:
            linhas += [f"> **{t['card']['titulo']}** — {t['card'].get('descricao', '')}", ""]
        for m in t["midias"]:
            linhas.append(f"![]({m.get('url')})")
        if t["citado"]:
            linhas += ["", f"> Citando @{t['citado'].get('autor_handle')}: {t['citado'].get('texto', '')}"]
        if t["nota"]:
            linhas += ["", "## Minha nota", t["nota"]]
        linhas += ["", f"[Abrir no X]({t['url']})", ""]
        return "\n".join(linhas)

    return app
