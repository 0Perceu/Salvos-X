"""Pastas por TEMA, atribuídas pelo Claude a partir de categorias.json (editável)."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from . import db

MODELO = "claude-opus-5-5"
ARQUIVO_CATEGORIAS = db.RAIZ / "categorias.json"
CORES = ["#1d9bf0", "#17bf63", "#f45d22", "#794bc4", "#e0245e", "#ffad1f", "#00a3a3", "#c2185b",
         "#5c6bc0", "#8d6e63", "#43a047", "#fb8c00", "#3949ab", "#00897b", "#757575"]

SISTEMA = """Você organiza os tweets que uma pessoa salvou no X (Twitter) em pastas por tema.
Para cada tweet, escolha de 1 a 3 temas da lista, do mais ao menos relevante. Use só nomes exatos da lista.
Escolha pelo assunto real do tweet, considerando o texto, o tweet citado, os links e o tipo de mídia.
Use "Outros" apenas quando nenhum tema servir. Responda com um resultado para cada id recebido.

Temas disponíveis:
{temas}"""


def carregar_temas() -> list[dict]:
    return json.loads(Path(ARQUIVO_CATEGORIAS).read_text(encoding="utf-8"))["temas"]


def sincronizar_temas(con: sqlite3.Connection) -> dict[str, int]:
    """Cria no banco os temas do arquivo (não apaga os que você criou pela interface)."""
    mapa = {}
    for i, t in enumerate(carregar_temas()):
        mapa[t["nome"]] = db.garantir_categoria(con, t["nome"], "tema", t.get("descricao", ""), CORES[i % len(CORES)])
    # Temas criados pelo app também valem.
    for r in con.execute("SELECT id, nome FROM categorias WHERE grupo = 'tema'"):
        mapa.setdefault(r["nome"], r["id"])
    con.commit()
    return mapa


def _descrever(t: sqlite3.Row) -> dict:
    midias = json.loads(t["midias"])
    citado = json.loads(t["citado"]) if t["citado"] else None
    d = {"id": t["id"], "autor": f"@{t['autor_handle']} ({t['autor_nome']})", "texto": (t["texto"] or "")[:1500]}
    if midias:
        d["midias"] = [m.get("tipo") for m in midias]
    links = json.loads(t["links"])
    if links:
        d["links"] = links[:5]
    if citado:
        d["cita"] = {"autor": f"@{citado.get('autor_handle')}", "texto": (citado.get("texto") or "")[:800]}
    return d


def _esquema(nomes: list[str]) -> dict:
    return {
        "type": "object",
        "properties": {
            "resultados": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "temas": {"type": "array", "items": {"type": "string", "enum": nomes}},
                    },
                    "required": ["id", "temas"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["resultados"],
        "additionalProperties": False,
    }


def _conteudo(lote: list[sqlite3.Row], com_imagens: bool) -> list[dict]:
    blocos = []
    if com_imagens:
        # Imagens ajudam muito em memes e prints com pouco texto.
        for t in lote:
            for m in json.loads(t["midias"])[:1]:
                if m.get("tipo") == "imagem" and m.get("url") and len((t["texto"] or "").strip()) < 80:
                    blocos.append({"type": "text", "text": f"Imagem do tweet {t['id']}:"})
                    blocos.append({"type": "image", "source": {"type": "url", "url": m["url"]}})
    blocos.append({"type": "text", "text": "Tweets:\n" + json.dumps([_descrever(t) for t in lote], ensure_ascii=False)})
    return blocos


def _chamar(cliente, temas: list[dict], lote: list[sqlite3.Row], com_imagens: bool) -> list[dict]:
    lista = "\n".join(f"- {t['nome']}: {t.get('descricao', '')}" for t in temas)
    resp = cliente.beta.messages.create(
        model=MODELO,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",  # se o modelo recusar, a API tenta outro automaticamente
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": _esquema([t["nome"] for t in temas])}},
        system=SISTEMA.format(temas=lista),
        messages=[{"role": "user", "content": _conteudo(lote, com_imagens)}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("o modelo recusou este lote")
    texto = next(b.text for b in resp.content if b.type == "text")
    return json.loads(texto)["resultados"]


def _gravar(con: sqlite3.Connection, mapa: dict[str, int], resultados: list[dict], ids_validos: set[str]) -> int:
    """Grava os temas de cada resultado {id, temas}. Devolve quantos tweets foram gravados."""
    feitos = 0
    for r in resultados:
        if r["id"] not in ids_validos:
            continue
        for nome in r["temas"][:3]:
            if nome in mapa:
                db.atribuir(con, r["id"], mapa[nome], "ia")
        con.execute("UPDATE tweets SET classificado_em = datetime('now') WHERE id = ?", (r["id"],))
        feitos += 1
    return feitos


def importar_classificacao(con: sqlite3.Connection, arquivo: str, refazer: bool = False) -> dict:
    """Aplica um arquivo {"resultados": [{"id", "temas"}]} feito fora do app (ex.: pelo Claude no chat), sem API.

    Os tweets precisam já estar no banco (rode `importar` antes). Só mexe nos tweets do arquivo.
    """
    dados = json.loads(Path(arquivo).read_text(encoding="utf-8"))
    resultados = dados["resultados"] if isinstance(dados, dict) else dados
    mapa = sincronizar_temas(con)
    no_banco = {r["id"] for r in con.execute("SELECT id FROM tweets")}
    ids = [r["id"] for r in resultados if r["id"] in no_banco]
    if refazer and ids:
        marcas = ",".join("?" * len(ids))
        con.execute(f"DELETE FROM tweet_categorias WHERE origem = 'ia' AND tweet_id IN ({marcas})", ids)
    desconhecidos = sorted({n for r in resultados for n in r["temas"] if n not in mapa})
    feitos = _gravar(con, mapa, resultados, no_banco)
    con.commit()
    return {"aplicados": feitos, "fora_do_banco": len(resultados) - len(ids), "temas_desconhecidos": desconhecidos}


def classificar(con: sqlite3.Connection, refazer: bool = False, lote_tamanho: int = 25,
                limite: int | None = None, com_imagens: bool = True, cliente=None) -> dict:
    import anthropic

    cliente = cliente or anthropic.Anthropic()
    mapa = sincronizar_temas(con)
    temas = carregar_temas()
    nomes_arquivo = {t["nome"] for t in temas}
    temas += [{"nome": n, "descricao": ""} for n in mapa if n not in nomes_arquivo]

    if refazer:
        con.execute("DELETE FROM tweet_categorias WHERE origem = 'ia'")
        con.execute("UPDATE tweets SET classificado_em = NULL")
        con.commit()
    sql = "SELECT * FROM tweets WHERE classificado_em IS NULL ORDER BY CAST(ordem_salvo AS INTEGER) DESC"
    pendentes = con.execute(sql + (f" LIMIT {int(limite)}" if limite else "")).fetchall()
    feitos = falhas = 0
    for i in range(0, len(pendentes), lote_tamanho):
        lote = pendentes[i:i + lote_tamanho]
        resultados = None
        for tentativa in range(3):
            try:
                resultados = _chamar(cliente, temas, lote, com_imagens and tentativa == 0)
                break
            except anthropic.RateLimitError:
                time.sleep(20 * (tentativa + 1))
            except anthropic.BadRequestError as e:
                # Uma imagem que sumiu derruba o pedido: tenta de novo sem imagens.
                print(f"  lote recusado pela API ({e.message[:120]}); tentando sem imagens…")
            except (anthropic.APIStatusError, anthropic.APIConnectionError, RuntimeError, ValueError) as e:
                print(f"  falha no lote: {e}")
                time.sleep(5)
        if resultados is None:
            falhas += len(lote)
            continue
        feitos += _gravar(con, mapa, resultados, {t["id"] for t in lote})
        con.commit()
        print(f"  {min(i + lote_tamanho, len(pendentes))}/{len(pendentes)} tweets classificados…")
    return {"classificados": feitos, "falhas": falhas, "pendentes": len(pendentes)}
