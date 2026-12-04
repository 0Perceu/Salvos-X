"""Teste de ponta a ponta do coletor contra o X falso (testes/x_falso.py).

  python testes/testar_coletor.py
Precisa do Chrome instalado (o mesmo que o app usa).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PY = sys.executable


def servidor(porta, *args):
    p = subprocess.Popen([PY, str(RAIZ / "testes" / "x_falso.py"), "--porta", str(porta), *args])
    time.sleep(3)
    return p


def sincronizar(dados, porta, *args, parar_apos=None):
    env = {**os.environ, "SALVOS_DADOS": dados}
    cmd = [PY, str(RAIZ / "salvos.py"), "sincronizar", "--sem-janela", "--sem-midias",
           "--base-url", f"http://localhost:{porta}", *args]
    p = subprocess.Popen(cmd, env=env, cwd=RAIZ)
    if parar_apos:
        time.sleep(parar_apos)
        Path(dados, "coleta-parar").write_text("x")
    p.wait(300)
    return json.loads(Path(dados, "coleta-status.json").read_text(encoding="utf-8"))


def preparar(dados):
    env = {**os.environ, "SALVOS_DADOS": dados}
    subprocess.run([PY, "-c", "from app import db; c=db.conectar(); db.gravar_estado(c,'auth_token','a'*40); c.commit()"],
                   env=env, cwd=RAIZ, check=True)


def post(url):
    urllib.request.urlopen(urllib.request.Request(url, method="POST")).read()


def main():
    falhas = []

    def conferir(nome, cond):
        print(("OK   " if cond else "FALHA") + " " + nome)
        if not cond:
            falhas.append(nome)

    # 1) coleta completa direta + incremental
    s1 = servidor(9921, "--total", "250")
    try:
        d = tempfile.mkdtemp()
        preparar(d)
        st = sincronizar(d, 9921)
        conferir("primeira coleta lê tudo (243 + 7 apagados)", st["total"] == 243 and st["fim_alcancado"])
        post("http://localhost:9921/_teste/adicionar/30")
        st = sincronizar(d, 9921)
        conferir("segunda coleta pega só os 30 novos e para cedo", st["novos"] == 30 and st["paginas"] <= 4)
        post("http://localhost:9921/_teste/remover/5")
        st = sincronizar(d, 9921, "--modo", "completo")
        import sqlite3
        n = sqlite3.connect(Path(d, "salvos.db")).execute("SELECT COUNT(removido_em) FROM tweets").fetchone()[0]
        conferir("releitura completa marca os 5 que saíram dos Salvos", n == 5)
    finally:
        s1.terminate()

    # 2) X recusa pedidos diretos + limite de velocidade + parar e continuar
    s2 = servidor(9922, "--total", "300", "--recusar-direto", "--limite", "7")
    try:
        d = tempfile.mkdtemp()
        preparar(d)
        st = sincronizar(d, 9922, parar_apos=20)
        conferir("parar guarda o progresso", st["resultado"] == "parado" and not st["fim_alcancado"])
        st = sincronizar(d, 9922)
        conferir("continua de onde parou e chega ao fim (292)", st["total"] == 292 and st["fim_alcancado"])
    finally:
        s2.terminate()

    print("\nTudo certo!" if not falhas else f"\n{len(falhas)} falha(s).")
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
