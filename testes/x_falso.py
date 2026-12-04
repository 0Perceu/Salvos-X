"""Um 'X' de mentira para testar o coletor sem conta real.

Imita o que importa: login por cookie, página /i/bookmarks que pede a API GraphQL 'Bookmarks'
com cabeçalhos (authorization, x-csrf-token, x-client-transaction-id), paginação por cursor
ao rolar, tweets indisponíveis, limite de velocidade (429) e recusa de pedidos repetidos.

  python testes/x_falso.py --porta 9911 --total 250 [--recusar-direto] [--limite 6]
"""
from __future__ import annotations

import argparse
import copy
import json
import secrets
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

AQUI = Path(__file__).resolve().parent
MODELO = AQUI.parent / "importar-antigos" / "salvos-x-2026-12-02-19-31-23.json"
POR_PAGINA = 20


def gerar(total: int, prefixo: int = 0) -> list[dict]:
    base = [i["tweet"] for i in json.loads(MODELO.read_text(encoding="utf-8"))["itens"] if i["fonte"] == "graphql"]
    itens = []
    for n in range(total):
        t = copy.deepcopy(base[n % len(base)])
        if t.get("__typename") == "TweetWithVisibilityResults":
            t = t["tweet"]
        tid = str(1900000000000000000 + prefixo * 100000 + n)
        t["rest_id"] = tid
        t["legacy"]["id_str"] = tid
        t["legacy"]["full_text"] = f"[falso {prefixo}-{n}] " + t["legacy"].get("full_text", "")
        itens.append(t)
    return itens


def app_falso(total: int, recusar_direto: bool, limite: int | None) -> FastAPI:
    app = FastAPI()
    st = {"lista": gerar(total), "pedidos": 0, "ids_usados": set(), "bloqueado_ate": 0, "log": []}

    def logado(req: Request) -> bool:
        return req.cookies.get("auth_token") == "a" * 40

    @app.get("/i/flow/login", response_class=HTMLResponse)
    def login():
        return """<html><body><h1>Entrar no X (falso)</h1>
        <button id=entrar onclick="document.cookie='auth_token='+'a'.repeat(40)+'; path=/';location='/home'">Entrar</button>
        <script>setTimeout(() => document.getElementById('entrar').click(), 4000)</script>
        </body></html>"""

    @app.get("/home", response_class=HTMLResponse)
    def home():
        return "<html><body>Página inicial</body></html>"

    @app.get("/i/bookmarks", response_class=HTMLResponse)
    def bookmarks(req: Request):
        if not logado(req):
            return RedirectResponse("/i/flow/login")
        html = """<html><body style="font:14px sans-serif"><h1>Salvos</h1><div id=lista></div>
<button id=tentar style="display:none" onclick="this.style.display='none';carregar()">Tentar novamente</button>
<div style="height:600px"></div>
<script>
document.cookie = 'ct0=CSRF123; path=/';
let cursor = null, carregando = false, fim = false;
async function carregar() {
  if (carregando || fim) return; carregando = true;
  const vars = {count: 20, includePromotedContent: true}; if (cursor) vars.cursor = cursor;
  const url = '/i/api/graphql/QID123/Bookmarks?variables=' + encodeURIComponent(JSON.stringify(vars)) + '&features=' + encodeURIComponent('{"a":true}');
  const r = await fetch(url, {headers: {authorization: 'Bearer XYZ', 'x-csrf-token': 'CSRF123',
     'x-client-transaction-id': Math.random().toString(36).slice(2), 'x-twitter-auth-type': 'OAuth2Session'}});
  carregando = false;
  if (r.status !== 200) { document.getElementById('tentar').style.display = 'block'; return; }
  const j = await r.json();
  const ents = j.data.bookmark_timeline_v2.timeline.instructions[0].entries;
  let n = 0;
  for (const e of ents) {
    if (e.entryId.startsWith('cursor-bottom')) cursor = e.content.value;
    else { n++; const d = document.createElement('div'); d.style.height = '120px'; d.textContent = e.entryId; document.getElementById('lista').appendChild(d); }
  }
  if (!n) fim = true;
}
addEventListener('scroll', () => { if (innerHeight + scrollY > document.body.scrollHeight - 300) carregar(); });
carregar();
</script></body></html>"""
        return HTMLResponse(html)

    @app.get("/i/api/graphql/{qid}/Bookmarks")
    def api(qid: str, req: Request, variables: str, features: str = ""):
        st["pedidos"] += 1
        if not logado(req) or req.headers.get("x-csrf-token") != req.cookies.get("ct0"):
            return JSONResponse({"errors": [{"message": "Forbidden"}]}, 403)
        tid = req.headers.get("x-client-transaction-id")
        if not tid:
            return JSONResponse({}, 404)
        if recusar_direto and tid in st["ids_usados"]:
            return JSONResponse({}, 404)
        st["ids_usados"].add(tid)
        if time.time() < st["bloqueado_ate"]:
            return JSONResponse({"errors": [{"message": "Rate limit"}]}, 429,
                                headers={"x-rate-limit-reset": str(int(st["bloqueado_ate"]))})
        if limite and st["pedidos"] % limite == 0:
            st["bloqueado_ate"] = time.time() + 3
            return JSONResponse({"errors": [{"message": "Rate limit"}]}, 429,
                                headers={"x-rate-limit-reset": str(int(st["bloqueado_ate"]))})
        v = json.loads(variables)
        ini = int(v["cursor"].split(":")[1]) if v.get("cursor") else 0
        st["log"].append(ini)
        fatia = st["lista"][ini:ini + POR_PAGINA]
        entradas = []
        for k, t in enumerate(fatia):
            sort = str(1890000000000000000 - (ini + k))
            if int(t["rest_id"]) % 37 == 0:  # alguns apagados
                res = {"__typename": "TweetTombstone", "tombstone": {}}
            else:
                res = t
            entradas.append({"entryId": f"tweet-{t['rest_id']}", "sortIndex": sort,
                             "content": {"entryType": "TimelineTimelineItem",
                                         "itemContent": {"itemType": "TimelineTweet", "tweet_results": {"result": res}}}})
        entradas.append({"entryId": f"cursor-top-{ini}", "sortIndex": "1", "content": {"cursorType": "Top", "value": f"t:{ini}"}})
        entradas.append({"entryId": f"cursor-bottom-{ini}", "sortIndex": "0",
                         "content": {"cursorType": "Bottom", "value": f"c:{ini + len(fatia)}" if fatia else f"c:{ini}"}})
        return {"data": {"bookmark_timeline_v2": {"timeline": {"instructions": [
            {"type": "TimelineAddEntries", "entries": entradas}]}}}}

    @app.post("/_teste/adicionar/{n}")
    def adicionar(n: int):
        st["lista"] = gerar(n, prefixo=len(st["log"]) + 7) + st["lista"]
        return {"total": len(st["lista"])}

    @app.post("/_teste/remover/{n}")
    def remover(n: int):
        st["lista"] = st["lista"][n:]
        return {"total": len(st["lista"])}

    @app.get("/_teste/log")
    def log():
        return {"pedidos": st["pedidos"], "inicios": st["log"], "total": len(st["lista"])}

    return app


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--porta", type=int, default=9911)
    p.add_argument("--total", type=int, default=250)
    p.add_argument("--recusar-direto", action="store_true")
    p.add_argument("--limite", type=int)
    a = p.parse_args()
    uvicorn.run(app_falso(a.total, a.recusar_direto, a.limite), host="127.0.0.1", port=a.porta, log_level="warning")
