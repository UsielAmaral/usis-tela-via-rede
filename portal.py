"""Captura de tela autorizada pelo usuário na janela do GNOME (xdg-desktop-portal)."""
import secrets
import sys

from gi.repository import Gio, GLib


class Portal:
    def __init__(self, ao_fechar):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.eu = self.bus.get_unique_name()[1:].replace(".", "_")
        self.ao_fechar = ao_fechar

    def _chamar(self, metodo, tipos, args, opcoes):
        tk = "t" + secrets.token_hex(6)
        caminho = f"/org/freedesktop/portal/desktop/request/{self.eu}/{tk}"
        resposta, lp = [], GLib.MainLoop()

        def recebeu(_b, _s, _p, _i, _n, par):
            resposta.extend(par.unpack())
            lp.quit()
        sub = self.bus.signal_subscribe(
            "org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request",
            "Response", caminho, None, 0, recebeu)
        opcoes["handle_token"] = GLib.Variant("s", tk)
        self.bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                           "org.freedesktop.portal.ScreenCast", metodo,
                           GLib.Variant(tipos, (*args, opcoes)), None, 0, -1, None)
        if not resposta:
            lp.run()
        self.bus.signal_unsubscribe(sub)
        if resposta[0] != 0:
            sys.exit("Captura de tela cancelada.")
        return resposta[1]

    def abrir(self):
        """Pede o monitor ao usuário. Devolve (fd do PipeWire, nó da tela)."""
        r = self._chamar("CreateSession", "(a{sv})", (), {
            "session_handle_token": GLib.Variant("s", "s" + secrets.token_hex(6))})
        ses = r["session_handle"]
        self.bus.signal_subscribe("org.freedesktop.portal.Desktop",
                                  "org.freedesktop.portal.Session", "Closed", ses, None, 0,
                                  lambda *a: self.ao_fechar())
        # 1 = monitor; 2 = cursor desenhado na imagem
        self._chamar("SelectSources", "(oa{sv})", (ses,), {
            "types": GLib.Variant("u", 1), "cursor_mode": GLib.Variant("u", 2)})
        print("Escolha o monitor na janela do GNOME e clique em Compartilhar.", flush=True)
        r = self._chamar("Start", "(osa{sv})", (ses, ""), {})
        ret, fds = self.bus.call_with_unix_fd_list_sync(
            "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.ScreenCast", "OpenPipeWireRemote",
            GLib.Variant("(oa{sv})", (ses, {})), None, 0, -1, None, None)
        return fds.get(ret.unpack()[0]), r["streams"][0][0]
