#!/usr/bin/env python3
"""Tela via Rede: transmite a tela e o som do PC para a TV (FCast Receiver) ou para o navegador.

App gráfico (GTK4 + libadwaita). Variáveis para testes:
TELA_TESTE=1  usa uma imagem e um som de teste em vez da tela.
TELA_SEM_SOM=1  transmite só a imagem.
"""
import errno
import ipaddress
import json
import os
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import fcast  # noqa: E402
from transmissao import (FONTE_AUDIO, FONTE_AUDIO_TESTE, FONTE_TESTE, Transmissao,  # noqa: E402,F401
                         descricao, fonte_tela, pt_h264, pt_opus, Gst)
from gi.repository import Adw, GLib, Gtk  # noqa: E402

APP_ID = "io.github.usielamaral.TelaViaRede"
ICONE = "usis-tela-via-rede"
PORTA = int(os.environ.get("TELA_PORTA", "8080"))
TESTE = os.environ.get("TELA_TESTE")
AUDIO = None if os.environ.get("TELA_SEM_SOM") else (FONTE_AUDIO_TESTE if TESTE else FONTE_AUDIO)
PAGINA = (Path(__file__).parent / "web" / "index.html").read_bytes()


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

    def parar(self):
        with self.trava:
            atual, self.atual = self.atual, None
        if atual:
            atual[1].parar()

    def _fim(self, tr):
        with self.trava:
            if self.atual and self.atual[1] is tr:
                self.atual = None


def criar_servidor(receptores, avisar):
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
                    avisar(f"TV conectada: {self.client_address[0]}")
                    ident, sdp = receptores.novo_whep(self._ler("application/sdp").decode())
                    self._enviar(201, "application/sdp", sdp.encode(), [("Location", f"/whep/{ident}")])
                    return
                dados = self._json()
                if self.path == "/oferta":
                    avisar(f"Navegador conectado: {self.client_address[0]}")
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


def em_segundo_plano(tarefa, pronto):
    """Roda tarefa() numa thread e entrega o resultado a pronto(resultado, erro) na thread da janela."""
    def rodar():
        ctx = GLib.MainContext.new()
        ctx.push_thread_default()  # D-Bus do Avahi entrega os sinais neste contexto, não no da janela
        try:
            r, e = tarefa(), None
        except (OSError, GLib.Error) as ex:
            r, e = None, ex
        finally:
            ctx.pop_thread_default()
        GLib.idle_add(lambda: pronto(r, e) and False)
    threading.Thread(target=rodar, daemon=True).start()


def mensagem_erro(e):
    if isinstance(e, OSError) and e.errno == errno.EADDRINUSE:
        return f"A porta {PORTA} já está em uso. Feche a outra cópia do Tela via Rede e tente de novo."
    return getattr(e, "message", None) or str(e)


class Janela(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Tela via Rede", default_width=480, default_height=600)
        self.tvs, self.opcoes = [], []
        self.portal = self.fd = self.receptores = self.servidor = self.emissor = None
        self.ativa = False

        self.toasts = Adw.ToastOverlay()
        vista = Adw.ToolbarView()
        cab = Adw.HeaderBar()
        self.btn_procurar = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Procurar TVs de novo")
        self.btn_procurar.connect("clicked", lambda *_: self.procurar())
        cab.pack_start(self.btn_procurar)
        vista.add_top_bar(cab)
        self.pilha = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        vista.set_content(self.pilha)
        self.toasts.set_child(vista)
        self.set_content(self.toasts)

        # procurando
        if hasattr(Adw, "Spinner"):  # libadwaita 1.6+
            spin = Adw.Spinner(width_request=48, height_request=48)
        else:  # 1.5 (Ubuntu 24.04, Zorin 18, Mint 22)
            spin = Gtk.Spinner(spinning=True, width_request=48, height_request=48, halign=Gtk.Align.CENTER)
        self.pilha.add_named(Adw.StatusPage(title="Procurando TVs…", child=spin,
                                            description="Buscando TVs com o FCast Receiver na rede."), "procurando")

        # escolher
        caixa = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                        margin_top=24, margin_bottom=24, margin_start=12, margin_end=12)
        caixa.append(Gtk.Label(label="Onde mostrar a tela?", css_classes=["title-2"]))
        caixa.append(Gtk.Label(label="Escolha e clique em Transmitir. O GNOME vai perguntar qual monitor compartilhar.",
                               wrap=True, justify=Gtk.Justification.CENTER, css_classes=["dim-label"]))
        self.lista = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        caixa.append(self.lista)
        self.btn_transmitir = Gtk.Button(label="Transmitir", halign=Gtk.Align.CENTER,
                                         css_classes=["pill", "suggested-action"])
        self.btn_transmitir.connect("clicked", lambda *_: self.transmitir())
        caixa.append(self.btn_transmitir)
        self.pilha.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=caixa, maximum_size=480),
                                                hscrollbar_policy=Gtk.PolicyType.NEVER), "escolher")

        # transmitindo
        corpo = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, halign=Gtk.Align.CENTER)
        self.endereco = Gtk.Label(selectable=True, css_classes=["title-2"], visible=False)
        corpo.append(self.endereco)
        self.conexao = Gtk.Label(css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER)
        corpo.append(self.conexao)
        self.btn_parar = Gtk.Button(label="Parar transmissão", halign=Gtk.Align.CENTER,
                                    css_classes=["pill", "destructive-action"])
        self.btn_parar.connect("clicked", lambda *_: self.parar())
        corpo.append(self.btn_parar)
        self.status = Adw.StatusPage(icon_name="video-display-symbolic", child=corpo)
        self.pilha.add_named(self.status, "transmitindo")

        self.connect("close-request", lambda *_: self._encerrar(esperar=True) or False)
        self.procurar()

    # --- telas ---
    def avisar(self, texto):
        self.toasts.add_toast(Adw.Toast(title=texto, timeout=5))

    def alerta(self, titulo, texto):
        d = Adw.AlertDialog(heading=titulo, body=texto)
        d.add_response("ok", "OK")
        d.present(self)

    def _estado(self, titulo, descricao, endereco=None, parar=True):
        self.status.set_title(titulo)
        self.status.set_description(descricao)
        self.endereco.set_visible(bool(endereco))
        self.endereco.set_label(endereco or "")
        self.conexao.set_label("")
        self.btn_parar.set_visible(parar)
        self.btn_procurar.set_sensitive(False)
        self.pilha.set_visible_child_name("transmitindo")

    def _voltar(self):
        self.btn_procurar.set_sensitive(True)
        self.btn_transmitir.set_sensitive(True)
        self.pilha.set_visible_child_name("escolher")

    # --- procurar TVs ---
    def procurar(self):
        self.btn_procurar.set_sensitive(False)
        self.pilha.set_visible_child_name("procurando")
        em_segundo_plano(fcast.descobrir, self._achou)

    def _achou(self, tvs, erro):
        self.tvs = tvs or []
        self.lista.remove_all()
        self.opcoes = []
        grupo = None
        itens = [(nome, f"TV com FCast · {ip}") for nome, ip, _p in self.tvs]
        itens.append(("Navegador da TV", "Abrir um endereço no navegador de qualquer aparelho da rede"))
        for titulo, sub in itens:
            marca = Gtk.CheckButton(group=grupo)
            grupo = grupo or marca
            linha = Adw.ActionRow(title=titulo, subtitle=sub, activatable_widget=marca)
            linha.add_prefix(marca)
            self.lista.append(linha)
            self.opcoes.append(marca)
        self.opcoes[0].set_active(True)
        self._voltar()
        if erro:
            self.avisar(f"Não consegui procurar TVs: {mensagem_erro(erro)}")
        elif not self.tvs:
            self.avisar("Nenhuma TV com FCast na rede.")

    # --- transmitir ---
    def transmitir(self):
        self.btn_transmitir.set_sensitive(False)
        escolha = next(i for i, m in enumerate(self.opcoes) if m.get_active())
        tv = self.tvs[escolha] if escolha < len(self.tvs) else None
        self._estado("Escolha o monitor", "Na janela do GNOME, escolha o monitor e clique em Compartilhar.",
                     parar=False)
        GLib.idle_add(lambda: self._iniciar(tv) and False)

    def _iniciar(self, tv):
        try:
            if TESTE:
                def nova_fonte():
                    return FONTE_TESTE
            else:
                from portal import Cancelado, Portal
                self.portal = Portal(lambda: GLib.idle_add(lambda: self._captura_fechada() and False))
                try:
                    fd, no = self.portal.abrir()
                    self.fd = fd
                except Cancelado as e:
                    self._encerrar()
                    self._voltar()
                    self.avisar(str(e))
                    return

                def nova_fonte():
                    # cada receptor recebe uma cópia própria do acesso à captura
                    return fonte_tela(os.dup(fd), no)
            self.receptores = Receptores(nova_fonte)
            self.servidor = criar_servidor(self.receptores, lambda t: GLib.idle_add(
                lambda: self.conexao.set_label(t) and False))
        except (OSError, GLib.Error) as e:
            self._encerrar()
            self._voltar()
            self.alerta("Não foi possível transmitir", mensagem_erro(e))
            return
        self.ativa = True
        if not tv:
            self._modo_navegador()
            return
        nome, ip, porta = tv
        self._estado(f"Abrindo em {nome}…", "Chamando o FCast Receiver da TV.", parar=True)

        def chamar():
            em = fcast.Emissor(ip, porta)
            try:
                em.tocar(f"http://{em.ip_local()}:{PORTA}/whep")
            except OSError:
                em.parar()
                raise
            return em
        em_segundo_plano(chamar, lambda em, erro: self._tv_respondeu(nome, em, erro))

    def _tv_respondeu(self, nome, em, erro):
        if not self.ativa:  # parou enquanto chamava a TV
            if em:
                threading.Thread(target=em.parar, daemon=True).start()
            return
        if erro:
            self._modo_navegador()
            self.avisar(f"Não consegui falar com {nome}: {mensagem_erro(erro)}")
            return
        self.emissor = em
        # o receptor só abre o player com o app em primeiro plano; em segundo plano ele trava até forçar a parada
        self._estado(f"Transmitindo para {nome}",
                     "Se a TV não abrir, deixe o FCast Receiver aberto na tela da TV "
                     "(ou force a parada dele), pare e transmita de novo.")

    def _modo_navegador(self):
        self._estado("Transmitindo", "Abra este endereço no navegador da TV:",
                     endereco=f"http://{ip_local()}:{PORTA}")

    def parar(self):
        self._encerrar()
        self._voltar()

    def _captura_fechada(self):
        if self.ativa:
            self.parar()
            self.avisar("Captura encerrada pelo GNOME.")

    def _encerrar(self, esperar=False):
        self.ativa = False
        em, self.emissor = self.emissor, None
        if em:
            if esperar:
                em.parar()
            else:
                threading.Thread(target=em.parar, daemon=True).start()
        if self.receptores:
            self.receptores.parar()
            self.receptores = None
        if self.servidor:
            self.servidor.shutdown()
            self.servidor.server_close()
            self.servidor = None
        if self.portal:
            self.portal.fechar()
            self.portal = None
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_startup(self):
        Adw.Application.do_startup(self)
        Gst.init(None)
        Gtk.Window.set_default_icon_name(ICONE)

    def do_activate(self):
        (self.get_active_window() or Janela(self)).present()


if __name__ == "__main__":
    raise SystemExit(App().run(None))
