"""Emissor FCast (protocolo v3, JSON sem TLS): acha as TVs da rede e manda abrir o WHEP do PC."""
import json
import socket
import struct
import threading
import time

from gi.repository import Gio, GLib

AVAHI = "org.freedesktop.Avahi"
PLAY, STOP, VERSION, PING, PONG, INITIAL = 1, 4, 11, 12, 13, 14


def descobrir(segundos=3):
    """Receptores FCast anunciados por mDNS: [(nome, ip, porta)]. Avahi pelo D-Bus."""
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    achados = {}

    def item(_c, _s, _p, _i, _sig, params):
        iface, proto, nome, tipo, dom, _f = params.unpack()
        if proto != 0:  # só IPv4
            return
        try:
            r = bus.call_sync(AVAHI, "/", f"{AVAHI}.Server", "ResolveService",
                              GLib.Variant("(iisssiu)", (iface, proto, nome, tipo, dom, -1, 0)),
                              None, 0, 3000, None).unpack()
        except GLib.Error:
            return
        achados[nome] = (nome, r[7], r[8])

    sub = bus.signal_subscribe(AVAHI, f"{AVAHI}.ServiceBrowser", "ItemNew", None, None, 0, item)
    try:
        (caminho,) = bus.call_sync(AVAHI, "/", f"{AVAHI}.Server", "ServiceBrowserNew",
                                   GLib.Variant("(iissu)", (-1, -1, "_fcast._tcp", "local", 0)),
                                   None, 0, 3000, None).unpack()
    except GLib.Error as e:
        bus.signal_unsubscribe(sub)
        raise OSError(f"Avahi indisponível: {e.message}")
    ctx = GLib.MainContext.ref_thread_default()  # a janela chama de outra thread
    fim = time.monotonic() + segundos
    while time.monotonic() < fim:
        ctx.iteration(False)
        time.sleep(0.05)
    bus.signal_unsubscribe(sub)
    bus.call_sync(AVAHI, caminho, f"{AVAHI}.ServiceBrowser", "Free", None, None, 0, 3000, None)
    return sorted(achados.values())


def _pacote(op, corpo=None):
    b = json.dumps(corpo).encode() if corpo is not None else b""
    return struct.pack("<IB", len(b) + 1, op) + b


class Emissor:
    """Uma conexão com uma TV. Responde Ping com Pong enquanto estiver aberta."""

    def __init__(self, ip, porta):
        self.sock = socket.create_connection((ip, porta), timeout=5)
        self.sock.settimeout(None)
        self.trava = threading.Lock()
        self.fechado = False
        threading.Thread(target=self._ler, daemon=True).start()
        self._enviar(VERSION, {"version": 3})
        time.sleep(0.3)  # o receptor descarta mensagens que chegam antes de processar a Version
        self._enviar(INITIAL, {"displayName": socket.gethostname(), "appName": "usis-tela", "appVersion": "0.1"})

    def ip_local(self):
        return self.sock.getsockname()[0]

    def tocar(self, url):
        # sem Stop antes, o receptor ignora uma URL igual à da sessão anterior
        self._enviar(STOP)
        time.sleep(1)
        self._enviar(PLAY, {"container": "application/x-whep", "url": url})

    def parar(self):
        self.fechado = True
        try:
            self._enviar(STOP)
            self.sock.close()
        except OSError:
            pass

    def _enviar(self, op, corpo=None):
        with self.trava:
            self.sock.sendall(_pacote(op, corpo))

    def _receber(self, n):
        dados = b""
        while len(dados) < n:
            parte = self.sock.recv(n - len(dados))
            if not parte:
                raise OSError("conexão fechada")
            dados += parte
        return dados

    def _ler(self):
        try:
            while True:
                tam, op = struct.unpack("<IB", self._receber(5))
                if tam > 1:
                    self._receber(tam - 1)
                if op == PING:
                    self._enviar(PONG)
        except OSError:
            pass
        if not self.fechado:
            print("TV desconectou do controle FCast.", flush=True)
