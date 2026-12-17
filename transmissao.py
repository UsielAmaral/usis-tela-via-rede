"""Uma transmissão WebRTC (GStreamer webrtcbin) para um navegador ou receptor WHEP."""
import os
import re
import threading

import gi
gi.require_version("Gst", "1.0")
gi.require_version("GstSdp", "1.0")
gi.require_version("GstWebRTC", "1.0")
from gi.repository import GLib, Gst, GstSdp, GstWebRTC  # noqa: E402


def fonte_tela(fd, no):
    return (f"pipewiresrc fd={fd} "
            # sem isto, se a tela falhar, o PipeWire usa a webcam no lugar
            f"stream-properties=props,node.target=(string){no},"
            "node.dont-fallback=true,node.dont-reconnect=true "
            # com a tela parada o GNOME não manda quadros; repete o último
            "keepalive-time=100 ! video/x-raw,max-framerate=30/1")


FONTE_TESTE = ("videotestsrc is-live=true pattern=ball ! "
               "timeoverlay font-desc=\"Sans 48\" ! video/x-raw,framerate=30/1")

# o que toca na saída de som padrão do PC (PipeWire atende o protocolo do PulseAudio)
# provide-clock=false: o relógio é o do sistema (ver Transmissao); com o da placa de som a TV congela a imagem
FONTE_AUDIO = "pulsesrc device=@DEFAULT_MONITOR@ provide-clock=false"
FONTE_AUDIO_TESTE = "audiotestsrc is-live=true wave=ticks volume=0.3"


def codificador(kbps):
    """H.264 pela GPU (VA-API) se houver; senão x264. TELA_X264=1 força o x264."""
    if not os.environ.get("TELA_X264") and Gst.ElementFactory.find("vah264lpenc"):
        # só aceita qualidade fixa (CQP): o bitrate varia com a imagem
        return ("videoconvert ! video/x-raw,format=NV12 ! "
                "vah264lpenc key-int-max=60 b-frames=0 ref-frames=1 qpi=26 qpp=28 ! ")
    return ("videoconvert ! video/x-raw,format=I420 ! "
            f"x264enc tune=zerolatency speed-preset=ultrafast bitrate={kbps} key-int-max=60 ! ")


def descricao(fonte, altura=720, kbps=6000, pt=96, audio=None, pt_audio=111):
    largura = altura * 16 // 9
    som = (f" {audio} ! audioconvert ! audioresample ! audio/x-raw,rate=48000,channels=2 ! "
           # sem descartar: buraco no som vira chiado/picote na TV
           "queue ! opusenc bitrate=128000 frame-size=20 ! rtpopuspay ! "
           f"application/x-rtp,media=audio,encoding-name=OPUS,payload={pt_audio} ! w.") if audio else ""
    return (f"{fonte} ! queue max-size-buffers=1 leaky=downstream ! "
            "videoscale add-borders=true ! "
            f"video/x-raw,width={largura},height={altura},pixel-aspect-ratio=1/1 ! "
            f"{codificador(kbps)}"
            # perfil que todo navegador decodifica em WebRTC
            "video/x-h264,profile=constrained-baseline ! "
            "rtph264pay config-interval=-1 aggregate-mode=zero-latency ! "
            f"application/x-rtp,media=video,encoding-name=H264,payload={pt} ! "
            "webrtcbin name=w bundle-policy=max-bundle" + som)


def pt_h264(sdp):
    """O tipo de payload que o receptor usa para H.264 (de preferência o perfil baseline)."""
    pts = re.findall(r"a=rtpmap:(\d+) H264/90000", sdp)
    if not pts:
        raise ValueError("o receptor não aceita H.264")
    for pt in pts:
        fmtp = re.search(rf"a=fmtp:{pt} (.*)", sdp)
        if fmtp and "packetization-mode=1" in fmtp.group(1) and "42e0" in fmtp.group(1):
            return int(pt)
    return int(pts[0])


def pt_opus(sdp):
    """O tipo de payload que o receptor usa para Opus, ou None se ele não quer som."""
    m = re.search(r"a=rtpmap:(\d+) opus/48000", sdp, re.I)
    return int(m.group(1)) if m else None


def _sdp(texto):
    res, msg = GstSdp.SDPMessage.new_from_text(texto)
    if res != GstSdp.SDPResult.OK:
        raise ValueError("SDP inválido")
    return msg


class Transmissao:
    """Navegador: o PC oferece e o navegador responde. WHEP: o receptor oferece e o PC responde.
    Sem trickle ICE: os candidatos do PC vão no SDP."""

    def __init__(self, desc, ao_fim, whep=False):
        self.ao_fim = ao_fim
        self.encerrada = False
        self.coleta_pronta = threading.Event()
        self.pipe = Gst.parse_launch(desc)
        # relógio monotônico do sistema, o mesmo do PipeWire: o da captura de tela pode parar quando a tela não muda
        self.pipe.use_clock(Gst.SystemClock.obtain())
        self.w = self.pipe.get_by_name("w")
        if not whep:
            self.w.connect("on-negotiation-needed", self._negociar)
        self.w.connect("notify::ice-gathering-state", self._coleta)
        self.w.connect("notify::connection-state", self._estado)
        self.bus = self.pipe.get_bus()
        self.bus.add_signal_watch()
        self.bus.connect("message::error", self._erro)
        self.pipe.set_state(Gst.State.PLAYING)

    def oferta(self, espera=15):
        if not self.coleta_pronta.wait(espera):
            raise TimeoutError("a captura não gerou a oferta a tempo")
        return self.w.get_property("local-description").sdp.as_text()

    def resposta(self, sdp):
        desc = GstWebRTC.WebRTCSessionDescription.new(GstWebRTC.WebRTCSDPType.ANSWER, _sdp(sdp))
        self.w.emit("set-remote-description", desc, None)

    def responder_oferta(self, sdp, espera=15):
        """WHEP. Chamar fora das threads do GStreamer (bloqueia até a coleta ICE)."""
        desc = GstWebRTC.WebRTCSessionDescription.new(GstWebRTC.WebRTCSDPType.OFFER, _sdp(sdp))
        p = Gst.Promise.new()
        self.w.emit("set-remote-description", desc, p)
        p.wait()
        p = Gst.Promise.new()
        self.w.emit("create-answer", None, p)
        p.wait()
        # guardar a resposta: a descrição pertence a ela e some se ela for liberada
        self._reply = p.get_reply()
        if self._reply is None or not self._reply.has_field("answer"):
            raise ValueError("oferta do receptor incompatível")
        p = Gst.Promise.new()
        self.w.emit("set-local-description", self._reply.get_value("answer"), p)
        p.wait()
        if not self.coleta_pronta.wait(espera):
            raise TimeoutError("a coleta de candidatos não terminou a tempo")
        return self.w.get_property("local-description").sdp.as_text()

    def parar(self):
        if self.encerrada:
            return
        self.encerrada = True
        self.bus.remove_signal_watch()
        # nunca de dentro de uma thread do GStreamer
        GLib.idle_add(lambda: self.pipe.set_state(Gst.State.NULL) and False)

    def _negociar(self, w):
        def criada(promise, _):
            # guardar a resposta: a oferta pertence a ela e some se ela for liberada
            resposta = promise.get_reply()
            w.emit("set-local-description", resposta.get_value("offer"), None)
        # pedir a oferta dentro deste sinal (thread do GStreamer) derruba o Python
        GLib.idle_add(lambda: w.emit("create-offer", None,
                                     Gst.Promise.new_with_change_func(criada, None)) and False)

    def _coleta(self, w, _p):
        if w.get_property("ice-gathering-state") == GstWebRTC.WebRTCICEGatheringState.COMPLETE:
            self.coleta_pronta.set()

    def _estado(self, w, _p):
        estado = w.get_property("connection-state")
        if estado == GstWebRTC.WebRTCPeerConnectionState.CONNECTED:
            print("Receptor conectado.", flush=True)
        elif estado in (GstWebRTC.WebRTCPeerConnectionState.FAILED,
                        GstWebRTC.WebRTCPeerConnectionState.CLOSED):
            print("Receptor desconectado.", flush=True)
            self.parar()
            self.ao_fim(self)

    def _erro(self, _bus, m):
        print("Erro na transmissão:", m.parse_error()[0].message, flush=True)
        self.parar()
        self.ao_fim(self)
