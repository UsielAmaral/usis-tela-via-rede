#!/usr/bin/env python3
"""Transmite a tela do PC para qualquer navegador da rede local (TV, Firestick, celular).

Uso: python3 app.py   (Ctrl+C encerra)
TELA_TESTE=1 python3 app.py   usa uma imagem e um som de teste em vez da tela.
TELA_SEM_SOM=1 python3 app.py   transmite só a imagem.

Se houver uma TV com o FCast Receiver na rede, a tela abre nela sozinha.
Sem FCast, basta abrir no navegador da TV o endereço mostrado.
"""
import ipaddress
import json
import os
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import fcast
from transmissao import (FONTE_AUDIO, FONTE_AUDIO_TESTE, FONTE_TESTE, Transmissao,  # noqa: F401
                         descricao, fonte_tela, pt_h264, pt_opus, Gst)
from gi.repository import GLib, GLibUnix

PORTA = int(os.environ.get("TELA_PORTA", "8080"))
TESTE = os.environ.get("TELA_TESTE")
AUDIO = None if os.environ.get("TELA_SEM_SOM") else (FONTE_AUDIO_TESTE if TESTE else FONTE_AUDIO)
PAGINA = (Path(__file__).parent / "web" / "index.html").read_bytes()
loop = GLib.MainLoop()


class Receptores:
    """Um receptor por vez: um novo substitui o anterior."""

    def __init__(self, nova_fonte):
        self.nova_fonte = nova_fonte
        self.trava = threading.Lock()
        self.atual = None  # (id, Transmissao)

    def novo(self):
        with self.trava:
            if self.atual:
                self.atual[1].parar()
            tr = Transmissao(descricao(self.nova_fonte(), audio=AUDIO), self._fim)
            self.atual = (secrets.token_urlsafe(12), tr)
            ident = self.atual[0]
        return ident, tr.oferta()

    def novo_whep(self, oferta):
        pt = pt_h264(oferta)
        pt_a = pt_opus(oferta)
        with self.trava:
            if self.atual:
                self.atual[1].parar()
            tr = Transmissao(descricao(self.nova_fonte(), pt=pt, audio=AUDIO if pt_a else None,
                                       pt_audio=pt_a), self._fim, whep=True)
            self.atual = (secrets.token_urlsafe(12), tr)
            ident = self.atual[0]
        try:
            return ident, tr.responder_oferta(oferta)
        except Exception:
            tr.parar()
            self._fim(tr)
            raise

    def encerrar(self, ident):
        with self.trava:
            if not self.atual or not secrets.compare_digest(self.atual[0], ident):
                raise KeyError("sessão desconhecida")
            tr = self.atual[1]
            self.atual = None
        tr.parar()

    def responder(self, ident, sdp):
        with self.trava:
            if not self.atual or not secrets.compare_digest(self.atual[0], ident):
                raise KeyError("sessão desconhecida")
            tr = self.atual[1]
        tr.resposta(sdp)

    def _fim(self, tr):
        with self.trava:
            if self.atual and self.atual[1] is tr:
                self.atual = None


def criar_servidor(receptores):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _rede_local(self):
            ip = ipaddress.ip_address(self.client_address[0])
            if ip.is_private or ip.is_loopback:
                return True
            self.send_error(403)
            return False

        def _enviar(self, codigo, tipo, corpo, extra=()):
            self.send_response(codigo)
            for nome, valor in extra:
                self.send_header(nome, valor)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corpo)

        def _ler(self, tipo):
            # exigir JSON ou SDP obriga o "preflight" do navegador: outro site não consegue postar
            if self.headers.get("Content-Type", "").split(";")[0].strip() != tipo:
                raise ValueError(f"esperado {tipo}")
            tamanho = int(self.headers.get("Content-Length", "0"))
            if not 0 <= tamanho <= 64 * 1024:
                raise ValueError("corpo grande demais")
            return self.rfile.read(tamanho)

        def _json(self):
            return json.loads(self._ler("application/json") or b"{}")

        def do_GET(self):
            if not self._rede_local():
                return
            if self.path != "/":
                self.send_error(404)
                return
            self._enviar(200, "text/html; charset=utf-8", PAGINA)

        def do_POST(self):
            if not self._rede_local():
                return
            try:
                if self.path == "/whep":
                    # receptor WHEP (ex.: FCast Receiver): ele oferece, o PC responde
                    print(f"Receptor WHEP pedindo a tela: {self.client_address[0]}", flush=True)
                    ident, sdp = receptores.novo_whep(self._ler("application/sdp").decode())
                    self._enviar(201, "application/sdp", sdp.encode(), [("Location", f"/whep/{ident}")])
                    return
                dados = self._json()
                if self.path == "/oferta":
                    print(f"Receptor pedindo a tela: {self.client_address[0]}", flush=True)
                    ident, sdp = receptores.novo()
                    self._enviar(200, "application/json", json.dumps({"id": ident, "sdp": sdp}).encode())
                elif self.path == "/resposta":
                    receptores.responder(str(dados.get("id", "")), str(dados.get("sdp", "")))
                    self._enviar(204, "text/plain", b"")
                else:
                    self.send_error(404)
            except (ValueError, KeyError, TimeoutError) as e:
                self._enviar(400, "text/plain; charset=utf-8", str(e).encode())

        def do_DELETE(self):
            if not self._rede_local():
                return
            if not self.path.startswith("/whep/"):
                self.send_error(404)
                return
            try:
                receptores.encerrar(self.path.removeprefix("/whep/"))
            except KeyError:
                self.send_error(404)
                return
            self._enviar(200, "text/plain", b"")

    s = ThreadingHTTPServer(("0.0.0.0", PORTA), H)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def ip_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.connect(("192.0.2.1", 9))  # não envia nada; só descobre a interface de saída
    return s.getsockname()[0]


def escolher_tv():
    try:
        tvs = fcast.descobrir()
    except OSError as e:
        print(e, flush=True)
        return None
    if len(tvs) <= 1:
        return tvs[0] if tvs else None
    for i, (nome, ip, _porta) in enumerate(tvs, 1):
        print(f"  {i}. {nome} ({ip})")
    while True:
        r = input("Número da TV (Enter = nenhuma): ").strip()
        if not r:
            return None
        if r.isdigit() and 1 <= int(r) <= len(tvs):
            return tvs[int(r) - 1]


def abrir_na_tv(tv):
    nome, ip, porta = tv
    try:
        em = fcast.Emissor(ip, porta)
        em.tocar(f"http://{em.ip_local()}:{PORTA}/whep")
    except OSError as e:
        print(f"Não consegui falar com {nome}: {e}", flush=True)
        return None
    print(f"Abrindo a tela em {nome} ({ip})...", flush=True)
    # o receptor só abre o player com o app em primeiro plano; em segundo plano ele trava até forçar a parada
    print("Se a TV não abrir, deixe o FCast Receiver aberto na tela (ou force a parada dele) e rode de novo.", flush=True)
    return em


def main():
    Gst.init(None)
    if TESTE:
        def nova_fonte():
            return FONTE_TESTE
    else:
        from portal import Portal
        portal = Portal(lambda: (print("Captura encerrada pelo GNOME."), loop.quit()))
        fd, no = portal.abrir()

        def nova_fonte():
            # cada receptor recebe uma cópia própria do acesso à captura
            return fonte_tela(os.dup(fd), no)

    criar_servidor(Receptores(nova_fonte))
    print("Procurando TVs com FCast...", flush=True)
    tv = escolher_tv()
    em = abrir_na_tv(tv) if tv else None
    if not em:
        print(f"\nNenhuma TV com FCast. Abra no navegador da TV:  http://{ip_local()}:{PORTA}", flush=True)
    print("Ctrl+C encerra.", flush=True)
    for sinal in (2, 15):  # SIGINT, SIGTERM
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sinal, loop.quit)
    loop.run()
    if em:
        em.parar()
    print("Transmissão encerrada.")


if __name__ == "__main__":
    try:
        main()
    except OSError as e:
        raise SystemExit(f"Não foi possível iniciar: {e}")
