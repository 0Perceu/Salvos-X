#!/usr/bin/env python3
"""Salvos do X — backup local e busca dos seus Salvos (bookmarks) do X.

O jeito fácil é dar dois cliques em INICIAR.bat (Windows). Pela linha de comando:

  python salvos.py servir                    # abre o app em http://localhost:8765
  python salvos.py sincronizar               # busca salvos novos e continua cavando os antigos
  python salvos.py sincronizar --modo completo  # relê a lista inteira (marca os que sumiram)
  python salvos.py midias                    # baixa imagens e vídeos que faltam
  python salvos.py classificar               # separa por tema com o Claude (precisa ANTHROPIC_API_KEY)
  python salvos.py importar arquivo.json     # importa um JSON do coletor antigo (v1)
  python salvos.py importar-classificacao temas.json  # aplica temas feitos pelo Claude no chat
"""
import argparse
import glob
import os
import sys
import threading
import webbrowser

from app import db, normalizar, regras


def arquivos(padroes):
    return [f for p in padroes for f in (glob.glob(p) or [p])]


def cmd_servir(a):
    import uvicorn
    from app.servidor import criar_app
    url = f"http://localhost:{a.porta}"
    print(f"\n  Salvos do X aberto em {url}\n  Deixe esta janela aberta enquanto usa o app. Para sair, feche-a.\n")
    if not a.sem_navegador:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(criar_app(), host="127.0.0.1", port=a.porta, log_level="warning")


def cmd_sincronizar(a):
    from app import coletor
    r = coletor.main(modo=a.modo, headless=a.sem_janela, base_url=a.base_url, midias=not a.sem_midias,
                     navegador=a.navegador)
    print(r)
    sys.exit(0 if r["resultado"] != "erro" else 1)


def cmd_importar(a):
    con = db.conectar()
    for arq in arquivos(a.arquivos):
        r = normalizar.importar_arquivo(con, arq)
        regras.aplicar(con, r["ids"])
        print(f"{arq}: {r['novo']} novos, {r['atualizado']} atualizados, {r['erro']} com erro")


def cmd_midias(a):
    from app import midias
    r = midias.baixar_pendentes(db.conectar(), tentar_erros=a.tentar_erros)
    print(f"{r['baixadas']} baixadas, {r['falhas']} falharam (de {r['total']} pendentes).")


def cmd_classificar(a):
    from app import classificar
    r = classificar.classificar(db.conectar(), refazer=a.refazer, limite=a.limite, com_imagens=not a.sem_imagens)
    print(f"{r['classificados']} classificados, {r['falhas']} falharam.")


def cmd_importar_classificacao(a):
    from app import classificar
    con = db.conectar()
    for arq in arquivos(a.arquivos):
        r = classificar.importar_classificacao(con, arq, refazer=a.refazer)
        print(f"{arq}: temas aplicados em {r['aplicados']} salvos.")


def cmd_regras(a):
    print(f"Pastas por tipo recalculadas para {regras.aplicar(db.conectar())} salvos.")


def main():
    p = argparse.ArgumentParser(description="Salvos do X")
    sub = p.add_subparsers(dest="comando")

    s = sub.add_parser("servir", help="abre o app")
    s.add_argument("--porta", type=int, default=8765)
    s.add_argument("--sem-navegador", action="store_true")
    s.set_defaults(f=cmd_servir)

    s = sub.add_parser("sincronizar", help="coleta os salvos do X")
    s.add_argument("--modo", choices=["sincronizar", "completo"], default="sincronizar")
    s.add_argument("--sem-janela", action="store_true", help="não mostra a janela do navegador (precisa já estar logado)")
    s.add_argument("--sem-midias", action="store_true")
    s.add_argument("--navegador", choices=["chrome", "msedge", "chromium"], help="força um navegador")
    s.add_argument("--base-url", default=os.environ.get("SALVOS_BASE_URL", "https://x.com"), help=argparse.SUPPRESS)
    s.set_defaults(f=cmd_sincronizar)

    s = sub.add_parser("importar", help="importa JSON do coletor antigo")
    s.add_argument("arquivos", nargs="+")
    s.set_defaults(f=cmd_importar)

    s = sub.add_parser("midias", help="baixa imagens e vídeos")
    s.add_argument("--tentar-erros", action="store_true")
    s.set_defaults(f=cmd_midias)

    s = sub.add_parser("classificar", help="temas com o Claude (API)")
    s.add_argument("--refazer", action="store_true")
    s.add_argument("--limite", type=int)
    s.add_argument("--sem-imagens", action="store_true")
    s.set_defaults(f=cmd_classificar)

    s = sub.add_parser("importar-classificacao", help="aplica arquivo de temas feito no chat")
    s.add_argument("arquivos", nargs="+")
    s.add_argument("--refazer", action="store_true")
    s.set_defaults(f=cmd_importar_classificacao)

    s = sub.add_parser("regras", help="recalcula as pastas por tipo")
    s.set_defaults(f=cmd_regras)

    a = p.parse_args()
    if not a.comando:  # sem nada: abre o app
        a = p.parse_args(["servir"])
    a.f(a)


if __name__ == "__main__":
    main()
