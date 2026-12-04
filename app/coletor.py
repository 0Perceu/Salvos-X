"""Coletor de Salvos do X.

Abre uma janela do Chrome (ou Edge) com um perfil só deste app, na página de Salvos do X.
O próprio site do X faz os pedidos à API interna; o coletor só:
  1. lê as respostas (tweets completos, com o cursor da próxima página);
  2. troca o cursor dos pedidos quando quer pular direto para outro ponto da lista
     (é assim que ele continua de onde parou, sem rolar milhares de tweets de novo);
  3. pede as páginas seguintes direto, com os mesmos cabeçalhos que o X usou,
     e se o X recusar, volta a rolar a página como uma pessoa faria.

Nada é enviado para fora: tudo fica em dados/.
"""
from __future__ import annotations

import gzip
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from . import db, normalizar, regras

PADRAO_BOOKMARKS = re.compile(r"/graphql/[^/]+/Bookmarks(\?|$)")
CABECALHOS_PROIBIDOS = {"cookie", "user-agent", "referer", "host", "accept-encoding", "content-length", "connection",
                        "origin"}
ESPERA_LOGIN_S = 15 * 60


def agora() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class Parado(Exception):
    pass


class Status:
    """Escreve dados/coleta-status.json, que o app lê para mostrar o progresso."""

    def __init__(self, modo: str):
        self.d = {"rodando": True, "modo": modo, "fase": "abrindo", "mensagem": "Abrindo o navegador…",
                  "paginas": 0, "vistos": 0, "novos": 0, "atualizados": 0, "indisponiveis": 0,
                  "inicio": agora(), "fim": None, "precisa_login": False, "espera_ate": None, "pid": os.getpid(),
                  "jeito": None, "erro": None}
        self.gravar()

    def __call__(self, **kw):
        self.d.update(kw)
        self.gravar()
        if "mensagem" in kw:
            print(f"[{datetime.now():%H:%M:%S}] {kw['mensagem']}", flush=True)

    def gravar(self):
        db.DADOS.mkdir(parents=True, exist_ok=True)
        tmp = db.ARQUIVO_STATUS.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False), encoding="utf-8")
        for _ in range(10):
            try:
                os.replace(tmp, db.ARQUIVO_STATUS)
                return
            except PermissionError:  # Windows: o app estava lendo o arquivo nesse instante
                time.sleep(0.05)


def trocar_cursor(url: str, cursor: str | None) -> str:
    partes = urlsplit(url)
    q = parse_qs(partes.query, keep_blank_values=True)
    variaveis = json.loads(q.get("variables", ["{}"])[0])
    if cursor:
        variaveis["cursor"] = cursor
    else:
        variaveis.pop("cursor", None)
    q["variables"] = [json.dumps(variaveis, separators=(",", ":"))]
    return urlunsplit(partes._replace(query=urlencode({k: v[0] for k, v in q.items()})))


class Coletor:
    def __init__(self, con: sqlite3.Connection, modo: str = "sincronizar", base_url: str = "https://x.com",
                 headless: bool = False, navegador: str | None = None, pausa=(1.2, 2.6), log=print):
        self.con, self.modo, self.base_url, self.headless = con, modo, base_url.rstrip("/"), headless
        self.navegador_preferido = navegador
        self.pausa = pausa
        self.status = Status(modo)
        self.respostas: list = []           # respostas 'Bookmarks' ainda não lidas
        self.modelo = None                  # (url, cabeçalhos) do último pedido que o próprio X fez
        self.cursor_desejado: str | None = None
        self.forcar_cursor = False
        self.direto_ok = True                # pedir páginas direto (rápido); se o X recusar, rola a página
        self.em_direto = False               # durante um pedido direto, as respostas vêm pelo evaluate
        self.ids_tocados: list[str] = []
        self.pasta_backup = db.PASTA_BRUTOS / datetime.now().strftime("%Y-%m-%d_%H%M%S")
        self.pw = self.contexto = self.page = None

    # ---------- navegador ----------
    def abrir(self):
        from playwright.sync_api import sync_playwright

        db.PERFIL_NAVEGADOR.mkdir(parents=True, exist_ok=True)
        self.pw = sync_playwright().start()
        opcoes = dict(user_data_dir=str(db.PERFIL_NAVEGADOR), headless=self.headless,
                      viewport={"width": 1000, "height": 900}, locale="pt-BR",
                      args=["--disable-blink-features=AutomationControlled"],
                      ignore_default_args=["--enable-automation"])
        canais = [self.navegador_preferido] if self.navegador_preferido else ["chrome", "msedge", None]
        erro = None
        for canal in canais:
            try:
                self.contexto = self.pw.chromium.launch_persistent_context(
                    **opcoes, **({"channel": canal} if canal and canal != "chromium" else {}))
                break
            except Exception as e:  # navegador não instalado: tenta o próximo
                erro = erro or e
        else:
            self.status(mensagem="Baixando um navegador para o coletor (só na primeira vez, ~150 MB)…")
            subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=False)
            try:
                self.contexto = self.pw.chromium.launch_persistent_context(**opcoes)
            except Exception:
                raise RuntimeError("Não consegui abrir o Chrome nem o Edge. Feche todas as janelas do coletor e "
                                   f"tente de novo. Detalhe: {str(erro).splitlines()[0][:200]}")
        token = db.ler_estado(self.con, "auth_token")
        if token:
            dominio = urlsplit(self.base_url).hostname or "x.com"
            onde = {"domain": "." + dominio, "path": "/"} if "." in dominio else {"url": self.base_url}
            self.contexto.add_cookies([{"name": "auth_token", "value": token, **onde, "httpOnly": True,
                                        "secure": self.base_url.startswith("https"), "sameSite": "Lax"}])
        self.page = self.contexto.pages[0] if self.contexto.pages else self.contexto.new_page()
        self.page.route(PADRAO_BOOKMARKS, self._interceptar)
        self.page.on("response", self._resposta)

    def fechar(self):
        for f in (lambda: self.contexto.close(), lambda: self.pw.stop()):
            try:
                f()
            except Exception:
                pass

    def _interceptar(self, route):
        req = route.request
        if self.em_direto:  # é o nosso próprio pedido direto: deixa passar como está
            return route.continue_()
        url = req.url
        if self.forcar_cursor:
            url = trocar_cursor(url, self.cursor_desejado)
        self.modelo = (url, {k: v for k, v in req.headers.items()
                             if k.lower() not in CABECALHOS_PROIBIDOS and not k.lower().startswith("sec-")})
        route.continue_(url=url) if url != req.url else route.continue_()

    def _resposta(self, resp):
        if not self.em_direto and PADRAO_BOOKMARKS.search(urlsplit(resp.url).path + "?"):
            self.respostas.append(resp)

    def esperar(self, ms: int):
        self.page.wait_for_timeout(ms)

    # ---------- parar ----------
    def conferir_parada(self):
        if db.ARQUIVO_PARAR.exists():
            raise Parado()

    def dormir(self, segundos: float):
        fim = time.time() + segundos
        while time.time() < fim:
            self.conferir_parada()
            self.esperar(int(min(1000, max(50, (fim - time.time()) * 1000))))

    # ---------- obter páginas ----------
    def _ler(self, resp) -> dict | None:
        try:
            if resp.status != 200:
                return {"_status": resp.status, "_cabecalhos": resp.headers}
            return resp.json()
        except Exception:
            return None

    def esperar_resposta(self, segundos: float) -> dict | None:
        fim = time.time() + segundos
        while time.time() < fim:
            if self.respostas:
                return self._ler(self.respostas.pop(0))
            self.esperar(250)
        return None

    def primeira_pagina(self, cursor: str | None) -> dict:
        self.cursor_desejado, self.forcar_cursor = cursor, cursor is not None
        self.respostas.clear()
        self.page.goto(self.base_url + "/i/bookmarks", wait_until="domcontentloaded")
        inicio_login = None
        limite = time.time() + 60
        while True:
            if inicio_login is None and time.time() > limite:
                return None  # a página não pediu os Salvos: quem chamou recarrega e tenta de novo
            dados = self.esperar_resposta(4)
            if dados is not None:
                return dados
            self.conferir_parada()
            url = self.page.url
            tela_login = any(p in url for p in ("/login", "/i/flow/", "/i/jf/", "onboarding", "/logout", "mode=login"))
            nos_salvos = urlsplit(url).path.startswith("/i/bookmarks")
            if tela_login or not nos_salvos:
                logado = any(c["name"] == "auth_token" for c in self.contexto.cookies())
                if logado and not tela_login:
                    # Entrou: o X costuma ir para a página inicial. Voltamos aos Salvos.
                    self.status(precisa_login=False, mensagem="Login feito. Abrindo os Salvos…")
                    self.respostas.clear()
                    self.page.goto(self.base_url + "/i/bookmarks", wait_until="domcontentloaded")
                    inicio_login, limite = None, time.time() + 60
                    continue
                if self.headless:
                    raise RuntimeError("Preciso que você entre no X. Abra o app e clique em Sincronizar uma vez.")
                inicio_login = inicio_login or time.time()
                limite = time.time() + 60
                self.status(fase="login", precisa_login=True,
                            mensagem="Entre na sua conta do X na janela que abriu. Eu espero e continuo sozinho.")
                if time.time() - inicio_login > ESPERA_LOGIN_S:
                    raise RuntimeError("Esperei 15 minutos pelo login e parei. Clique em Sincronizar de novo.")
            elif inicio_login is None and self.modelo is None:
                # Página dos Salvos aberta mas nenhum pedido ainda: dá um empurrão.
                self.page.mouse.wheel(0, 400)

    def pagina_direta(self, cursor: str) -> dict | None:
        """Pede a próxima página com os mesmos cabeçalhos do X. None = o X recusou este jeito."""
        url, cab = self.modelo
        url = trocar_cursor(url, cursor)
        self.em_direto = True
        try:
            r = self._buscar_no_navegador(url, cab)
        finally:
            self.esperar(150)  # deixa passar os eventos do nosso próprio pedido
            self.em_direto = False
            self.respostas.clear()
        if r["status"] == 200:
            try:
                dados = json.loads(r["texto"])
                if "data" in dados:
                    return dados
            except ValueError:
                pass
            return None
        if r["status"] == 429:
            return {"_status": 429, "_cabecalhos": {"x-rate-limit-reset": r.get("reset")}}
        return None

    def _buscar_no_navegador(self, url, cab) -> dict:
        return self.page.evaluate(
            """async ([url, cab]) => {
                 const ct0 = (document.cookie.match(/(?:^|; )ct0=([^;]+)/) || [])[1];
                 if (ct0) cab['x-csrf-token'] = ct0;
                 try {
                   const r = await fetch(url, {headers: cab, credentials: 'include'});
                   return {status: r.status, reset: r.headers.get('x-rate-limit-reset'), texto: await r.text()};
                 } catch (e) { return {status: 0, texto: String(e)}; }
               }""",
            [url, cab],
        )

    def pagina_rolando(self, cursor: str) -> dict | None:
        """Rola a página do X para ele pedir mais; o pedido sai com o nosso cursor."""
        self.respostas.clear()
        self.cursor_desejado, self.forcar_cursor = cursor, True
        fim = time.time() + 45
        while time.time() < fim:
            self.conferir_parada()
            if self.respostas:
                return self._ler(self.respostas.pop(0))
            try:
                botao = self.page.get_by_role("button", name=re.compile("Tentar novamente|Retry|Try again", re.I))
                if botao.count():
                    botao.first.click(timeout=2000)
            except Exception:
                pass
            self.page.mouse.wheel(0, 2400)
            self.page.keyboard.press("End")
            self.esperar(700)
        return None

    def proxima(self, cursor: str) -> dict | None:
        if self.direto_ok and self.modelo:
            dados = self.pagina_direta(cursor)
            if dados is not None:
                return dados
            self.direto_ok = False
            self.status(jeito="rolando", mensagem="O X recusou o pedido direto; continuando pela rolagem da página.")
        return self.pagina_rolando(cursor)

    # ---------- gravar ----------
    def processar(self, dados: dict, numero: int) -> dict:
        self.pasta_backup.mkdir(parents=True, exist_ok=True)
        with gzip.open(self.pasta_backup / f"{numero:05d}.json.gz", "wt", encoding="utf-8") as f:
            json.dump(dados, f, ensure_ascii=False)
        pagina = normalizar.ler_pagina(dados)
        novos = 0
        for item in pagina["tweets"]:
            t = normalizar.normalizar_graphql(item["tweet"])
            if not t:
                continue
            r = normalizar.gravar(self.con, t, "graphql", item["sortIndex"], item["tweet"], visto=True)
            novos += r == "novo"
            self.ids_tocados.append(t["id"])
        for tid in pagina["indisponiveis"]:
            self.con.execute("UPDATE tweets SET indisponivel_em = COALESCE(indisponivel_em, datetime('now')), "
                             "visto_em = datetime('now'), removido_em = NULL WHERE id = ?", (tid,))
        self.con.commit()
        s = self.status.d
        self.status(paginas=s["paginas"] + 1, vistos=s["vistos"] + len(pagina["tweets"]), novos=s["novos"] + novos,
                    indisponiveis=s["indisponiveis"] + len(pagina["indisponiveis"]))
        return {"n": len(pagina["tweets"]) + len(pagina["indisponiveis"]), "novos": novos, "cursor": pagina["cursor"]}

    def obter(self, cursor: str | None, primeira: bool) -> dict:
        """Busca uma página, esperando o limite de velocidade do X quando preciso."""
        for tentativa in range(8):
            self.conferir_parada()
            try:
                dados = self.primeira_pagina(cursor) if primeira else self.proxima(cursor)
            except (Parado, RuntimeError):
                raise
            except Exception as e:  # internet caiu, página travou etc.
                print(f"  falha ao buscar página: {e}", flush=True)
                dados = None
            if dados and "_status" not in dados:
                return dados
            if dados and dados.get("_status") == 429:
                reset = (dados.get("_cabecalhos") or {}).get("x-rate-limit-reset")
                espera = min(max(int(reset) - time.time() + 5, 30), 16 * 60) if reset else 60 * (tentativa + 1)
                ate = datetime.fromtimestamp(time.time() + espera).strftime("%H:%M")
                self.status(espera_ate=ate, mensagem=f"O X pediu uma pausa (limite de velocidade). Continuo às {ate}…")
                self.dormir(espera)
                self.status(espera_ate=None, mensagem="Continuando…")
                primeira = primeira or not self.direto_ok
                continue
            # Falha sem resposta: espera um pouco e tenta de novo recarregando a página.
            self.status(mensagem="O X não respondeu. Tentando de novo…")
            self.dormir(10 * (tentativa + 1))
            primeira = True
        raise RuntimeError("O X não está respondendo. Tente de novo mais tarde (o progresso foi guardado).")

    # ---------- percursos ----------
    def percorrer(self, cursor: str | None, parar_em_conhecidos: bool, guardar_fundo: bool) -> bool:
        """Anda pela lista de Salvos. Retorna True se chegou ao fim da lista."""
        dados = self.obter(cursor, primeira=True)
        paginas_sem_novos = 0
        while True:
            r = self.processar(dados, self.status.d["paginas"] + 1)
            if guardar_fundo and r["cursor"]:
                db.gravar_estado(self.con, "cursor_fundo", r["cursor"])
                self.con.commit()
            s = self.status.d
            self.status(mensagem=f"{s['vistos']} salvos lidos, {s['novos']} novos…")
            if r["n"] == 0 or not r["cursor"] or r["cursor"] == cursor:
                return True
            paginas_sem_novos = paginas_sem_novos + 1 if r["novos"] == 0 else 0
            if parar_em_conhecidos and paginas_sem_novos >= 2:
                self.cursor_parada = r["cursor"]
                return False
            cursor = r["cursor"]
            self.dormir(random.uniform(*self.pausa))
            dados = self.obter(cursor, primeira=False)

    def rodar(self) -> dict:
        db.ARQUIVO_PARAR.unlink(missing_ok=True)
        coleta_id = self.con.execute("INSERT INTO coletas (modo) VALUES (?)", (self.modo,)).lastrowid
        self.con.commit()
        inicio = self.con.execute("SELECT datetime('now')").fetchone()[0]
        resultado = "ok"
        try:
            self.abrir()
            self.status(fase="coletando", jeito="direto", mensagem="Abrindo os Salvos do X…")
            fim_alcancado = db.ler_estado(self.con, "fim_alcancado", False)
            fundo = db.ler_estado(self.con, "cursor_fundo")

            if self.modo == "completo":
                self.status(fase="tudo", mensagem="Relendo todos os seus Salvos, do mais novo ao mais antigo…")
                if self.percorrer(None, parar_em_conhecidos=False, guardar_fundo=False):
                    db.gravar_estado(self.con, "fim_alcancado", True)
                    self.con.execute("UPDATE tweets SET removido_em = datetime('now') WHERE fonte = 'graphql' "
                                     "AND removido_em IS NULL AND (visto_em IS NULL OR visto_em < ?)", (inicio,))
            else:
                # 1) Do topo: pega os salvos novos e para quando só encontra os que já conhece.
                self.status(fase="novos", mensagem="Procurando salvos novos…")
                self.cursor_parada = None
                if self.percorrer(None, parar_em_conhecidos=True, guardar_fundo=fundo is None):
                    fim_alcancado = True
                    db.gravar_estado(self.con, "fim_alcancado", True)
                db.gravar_estado(self.con, "ja_sincronizou", True)
                self.con.commit()
                # 2) Ainda não chegou ao fim da lista: continua cavando os antigos de onde parou.
                if not fim_alcancado:
                    fundo = db.ler_estado(self.con, "cursor_fundo") or self.cursor_parada
                    self.status(fase="antigos", mensagem="Buscando os salvos mais antigos, de onde parei da última vez…")
                    if self.percorrer(fundo, parar_em_conhecidos=False, guardar_fundo=True):
                        db.gravar_estado(self.con, "fim_alcancado", True)
            db.gravar_estado(self.con, "ultima_sincronizacao", agora())
            self.con.commit()
        except Parado:
            resultado = "parado"
            self.status(mensagem="Parado por você. O progresso foi guardado; da próxima vez continuo daqui.")
        except Exception as e:
            resultado = "erro"
            self.status(erro=str(e), mensagem=f"Erro: {e}")
        finally:
            self.fechar()
            self.con.commit()
            db.ARQUIVO_PARAR.unlink(missing_ok=True)

        if self.ids_tocados:
            regras.aplicar(self.con, list(dict.fromkeys(self.ids_tocados)))
        s = self.status.d
        self.con.execute("UPDATE coletas SET fim = datetime('now'), paginas = ?, novos = ?, vistos = ?, resultado = ? "
                         "WHERE id = ?", (s["paginas"], s["novos"], s["vistos"], resultado, coleta_id))
        self.con.commit()
        return {"resultado": resultado, **{k: s[k] for k in ("paginas", "vistos", "novos", "indisponiveis")}}


def depois_da_coleta(con: sqlite3.Connection, status: Status, baixar_midias: bool = True):
    """Baixa mídias e, se houver chave da API, classifica os novos por tema."""
    from . import midias

    if baixar_midias:
        status(fase="midias", mensagem="Guardando imagens e vídeos no seu computador…")
        r = midias.baixar_pendentes(con, progresso=lambda n, tot: status(
            mensagem=f"Guardando imagens e vídeos: {n} de {tot}…"))
        status(midias=r)
    if os.environ.get("ANTHROPIC_API_KEY"):
        from . import classificar
        pend = con.execute("SELECT COUNT(*) FROM tweets WHERE classificado_em IS NULL").fetchone()[0]
        if pend:
            status(fase="temas", mensagem=f"Separando {pend} salvos por tema com o Claude…")
            try:
                classificar.classificar(con)
            except Exception as e:
                status(mensagem=f"Não consegui classificar por tema agora: {e}")


def main(modo: str = "sincronizar", headless: bool = False, base_url: str = "https://x.com", midias: bool = True,
         navegador: str | None = None):
    con = db.conectar()
    c = Coletor(con, modo=modo, base_url=base_url, headless=headless, navegador=navegador)
    r = c.rodar()
    if r["resultado"] != "erro":
        try:
            depois_da_coleta(con, c.status, baixar_midias=midias)
        except Exception as e:
            c.status(mensagem=f"Coleta feita, mas falhou ao guardar mídias: {e}")
    total = con.execute("SELECT COUNT(*) FROM tweets").fetchone()[0]
    fim = db.ler_estado(con, "fim_alcancado", False)
    final = {"parado": "Parado. Da próxima vez continuo de onde parei.",
             "erro": c.status.d.get("mensagem"),
             "ok": f"Pronto! {r['novos']} novos. Você tem {total} salvos guardados"
                   + ("." if fim else " (ainda faltam salvos antigos: clique em Sincronizar de novo).")}[r["resultado"]]
    c.status(rodando=False, fase="fim", fim=agora(), resultado=r["resultado"], mensagem=final, total=total,
             fim_alcancado=fim)
    return r
