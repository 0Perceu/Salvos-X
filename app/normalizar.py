"""Transforma as respostas internas do X (GraphQL) em registros simples, e grava no banco."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import db


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _data_x(s: str | None) -> str | None:
    """'Wed Oct 10 20:19:24 +0000 2018' -> ISO 8601."""
    if not s:
        return None
    try:
        return datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y").astimezone(timezone.utc).isoformat()
    except ValueError:
        return s


INDISPONIVEIS = ("TweetTombstone", "TweetUnavailable")


def desembrulhar(r: dict | None) -> dict | None:
    if not r:
        return None
    if r.get("__typename") == "TweetWithVisibilityResults" and r.get("tweet"):
        return r["tweet"]
    if r.get("__typename") in INDISPONIVEIS:
        return None
    return r


def _usuario(r: dict) -> dict:
    u = ((r.get("core") or {}).get("user_results") or {}).get("result") or {}
    leg = u.get("legacy") or {}
    core = u.get("core") or {}
    avatar = (u.get("avatar") or {}).get("image_url") or leg.get("profile_image_url_https")
    return {
        "autor_id": u.get("rest_id"),
        "autor_handle": core.get("screen_name") or leg.get("screen_name"),
        "autor_nome": core.get("name") or leg.get("name"),
        "autor_avatar": avatar,
    }


def _midias(leg: dict) -> list[dict]:
    saida = []
    for m in (leg.get("extended_entities") or {}).get("media") or (leg.get("entities") or {}).get("media") or []:
        item = {
            "tipo": {"photo": "imagem", "video": "video", "animated_gif": "gif"}.get(m.get("type"), m.get("type")),
            "url": m.get("media_url_https"),
            "largura": (m.get("original_info") or {}).get("width"),
            "altura": (m.get("original_info") or {}).get("height"),
        }
        if m.get("ext_alt_text"):
            item["alt"] = m["ext_alt_text"]
        variantes = [v for v in (m.get("video_info") or {}).get("variants") or [] if v.get("content_type") == "video/mp4"]
        if variantes:
            item["video_url"] = max(variantes, key=lambda v: v.get("bitrate") or 0)["url"]
        saida.append(item)
    return saida


def _texto(r: dict, leg: dict) -> str:
    nota = (((r.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {})
    texto = nota.get("text") or leg.get("full_text") or ""
    urls = ((nota.get("entity_set") or {}).get("urls") or []) + ((leg.get("entities") or {}).get("urls") or [])
    for m in (leg.get("extended_entities") or {}).get("media") or []:
        if m.get("url"):
            texto = texto.replace(m["url"], "")
    for u in urls:
        if u.get("url") and u.get("expanded_url"):
            texto = texto.replace(u["url"], u["expanded_url"])
    return texto.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").strip()


def _card(r: dict) -> dict | None:
    leg = (r.get("card") or {}).get("legacy") or {}
    valores = leg.get("binding_values") or []
    if isinstance(valores, dict):  # formato antigo
        valores = [{"key": k, "value": v} for k, v in valores.items()]
    v = {}
    for b in valores:
        val = b.get("value") or {}
        v[b.get("key")] = val.get("string_value") or (val.get("image_value") or {}).get("url")
    titulo = v.get("title")
    if not titulo:
        return None
    imagem = next((v[k] for k in ("thumbnail_image_original", "summary_photo_image_original",
                                   "photo_image_full_size_original", "thumbnail_image_large") if v.get(k)), None)
    return {"titulo": titulo, "descricao": v.get("description") or "", "dominio": v.get("domain") or v.get("vanity_url") or "",
            "imagem": imagem}


def _artigo(r: dict) -> dict | None:
    a = ((r.get("article") or {}).get("article_results") or {}).get("result") or {}
    if not a.get("title"):
        return None
    return {"titulo": a["title"], "descricao": a.get("preview_text") or "", "dominio": "Artigo no X", "imagem": None}


def normalizar_graphql(r: dict) -> dict | None:
    r = desembrulhar(r)
    if not r or not r.get("legacy"):
        return None
    leg = r["legacy"]
    usuario = _usuario(r)
    tid = r.get("rest_id") or leg.get("id_str")
    citado = None
    if r.get("quoted_status_result"):
        q = normalizar_graphql(r["quoted_status_result"].get("result"))
        if q:
            citado = {k: q[k] for k in ("id", "url", "autor_handle", "autor_nome", "autor_avatar", "texto",
                                         "criado_em", "midias", "extra")}
    links = [u.get("expanded_url") for u in (leg.get("entities") or {}).get("urls") or [] if u.get("expanded_url")]
    midias = _midias(leg)
    card = _card(r) or _artigo(r)
    extra = " ".join(filter(None, [card and card["titulo"], card and card["descricao"]] + [m.get("alt") for m in midias]))
    return {
        "id": tid,
        "url": f"https://x.com/{usuario['autor_handle'] or 'i'}/status/{tid}",
        **usuario,
        "texto": _texto(r, leg),
        "extra": extra,
        "criado_em": _data_x(leg.get("created_at")),
        "idioma": leg.get("lang"),
        "curtidas": _int(leg.get("favorite_count")),
        "retweets": _int(leg.get("retweet_count")),
        "respostas": _int(leg.get("reply_count")),
        "visualizacoes": _int((r.get("views") or {}).get("count")),
        "links": links,
        "midias": midias,
        "citado": citado,
        "card": card,
        "conversa_id": leg.get("conversation_id_str"),
        "resposta_a": leg.get("in_reply_to_status_id_str"),
        "eh_thread": int(bool(leg.get("in_reply_to_user_id_str"))
                         and leg.get("in_reply_to_user_id_str") == leg.get("user_id_str")),
    }


def normalizar_dom(d: dict, tid: str) -> dict:
    """Formato das coletas antigas lidas da tela (v1)."""
    midias = [{"tipo": "imagem", "url": u.split("?")[0] + "?format=jpg&name=large" if "pbs.twimg.com/media" in u else u}
              for u in d.get("imagens") or []]
    if d.get("temVideo"):
        midias.append({"tipo": "video", "url": d.get("poster")})
    links = [l for l in d.get("links") or [] if "x.com/" not in l and "twitter.com/" not in l]
    return {
        "id": tid, "url": d.get("url") or f"https://x.com/i/status/{tid}",
        "autor_id": None, "autor_handle": d.get("handle"), "autor_nome": d.get("nome"), "autor_avatar": d.get("avatar"),
        "texto": d.get("texto") or "", "extra": "", "criado_em": d.get("data"), "idioma": None,
        "curtidas": None, "retweets": None, "respostas": None, "visualizacoes": None,
        "links": links, "midias": midias, "citado": None, "card": None, "conversa_id": None, "resposta_a": None,
        "eh_thread": 0,
    }


# ---------- páginas da timeline de Salvos ----------

def ler_pagina(json_pagina: dict) -> dict:
    """Extrai de uma resposta 'Bookmarks' os tweets (em ordem), os indisponíveis e o cursor da próxima página."""
    tweets, indisponiveis, cursor = [], [], None

    def andar(no):
        nonlocal cursor
        if isinstance(no, list):
            for x in no:
                andar(x)
            return
        if not isinstance(no, dict):
            return
        conteudo = no.get("content")
        if no.get("entryId") and isinstance(conteudo, dict):
            eid = no["entryId"]
            if conteudo.get("cursorType") == "Bottom" or eid.startswith("cursor-bottom"):
                cursor = conteudo.get("value") or cursor
                return
            ic = conteudo.get("itemContent") or {}
            res = (ic.get("tweet_results") or {}).get("result")
            if res is not None or "tweet_results" in ic:
                tid = eid.split("-", 1)[1] if eid.startswith("tweet-") else None
                if res and res.get("__typename") not in INDISPONIVEIS:
                    tweets.append({"sortIndex": no.get("sortIndex"), "tweet": res})
                elif tid:
                    indisponiveis.append(tid)
                return
        for v in no.values():
            andar(v)

    andar(json_pagina)
    return {"tweets": tweets, "indisponiveis": indisponiveis, "cursor": cursor}


COLUNAS = ["id", "url", "autor_id", "autor_handle", "autor_nome", "autor_avatar", "texto", "extra", "criado_em",
           "idioma", "curtidas", "retweets", "respostas", "visualizacoes", "links", "midias", "citado", "card",
           "conversa_id", "resposta_a", "eh_thread", "ordem_salvo", "fonte", "bruto"]


def gravar(con: sqlite3.Connection, t: dict, fonte: str, ordem: str | None, bruto: dict, visto: bool = False) -> str:
    """Insere ou atualiza. Retorna 'novo', 'atualizado' ou 'ignorado'."""
    atual = con.execute("SELECT fonte, ordem_salvo FROM tweets WHERE id = ?", (t["id"],)).fetchone()
    if atual and atual["fonte"] == "graphql" and fonte == "dom":
        return "ignorado"
    linha = {**t, "links": json.dumps(t["links"]), "midias": json.dumps(t["midias"]),
             "citado": json.dumps(t["citado"], ensure_ascii=False) if t.get("citado") else None,
             "card": json.dumps(t["card"], ensure_ascii=False) if t.get("card") else None,
             "ordem_salvo": ordem or (atual["ordem_salvo"] if atual else None),
             "fonte": fonte, "bruto": json.dumps(bruto, ensure_ascii=False)}
    valores = [linha.get(c) for c in COLUNAS]
    atualizar = ", ".join(f"{c} = excluded.{c}" for c in COLUNAS if c != "id")
    con.execute(
        f"INSERT INTO tweets ({', '.join(COLUNAS)}) VALUES ({', '.join('?' * len(COLUNAS))}) "
        f"ON CONFLICT(id) DO UPDATE SET {atualizar}",
        valores,
    )
    if visto:
        con.execute("UPDATE tweets SET visto_em = datetime('now'), removido_em = NULL, indisponivel_em = NULL "
                    "WHERE id = ?", (t["id"],))
    db.atualizar_fts(con, t["id"])
    return "atualizado" if atual else "novo"


def importar_arquivo(con: sqlite3.Connection, caminho: Path | str) -> dict:
    """Importa um JSON do coletor antigo (v1: extensão/console)."""
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    itens = dados["itens"] if isinstance(dados, dict) else dados
    contagem = {"novo": 0, "atualizado": 0, "ignorado": 0, "erro": 0}
    ids = []
    for item in itens:
        try:
            if item.get("fonte") == "graphql":
                t, bruto = normalizar_graphql(item["tweet"]), item["tweet"]
            else:
                t, bruto = normalizar_dom(item["dom"], item["id"]), item["dom"]
            if not t:
                contagem["erro"] += 1
                continue
            r = gravar(con, t, item.get("fonte", "dom"), item.get("sortIndex"), bruto)
            contagem[r] += 1
            if r != "ignorado":
                ids.append(t["id"])
        except Exception as e:  # um tweet estranho não pode parar a importação
            contagem["erro"] += 1
            print(f"  aviso: não consegui ler o item {item.get('id')}: {e}")
    con.commit()
    contagem["ids"] = ids
    return contagem
