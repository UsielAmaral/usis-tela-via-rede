# Tela via Rede

Transmite a tela e o som do PC (Linux, GNOME Wayland) para a TV da rede local, sem digitar nada na TV.
Se a TV tem o **FCast Receiver** (ex.: Fire TV Stick, Android TV), o PC a encontra sozinho e abre a tela nela.
Sem FCast, qualquer navegador da rede serve (Silk, smart TV, celular, outro PC). Usa WebRTC, sem cadastro e sem nuvem.

## Instalar

| Seu sistema | Baixe |
|---|---|
| Ubuntu 24.10 ou mais novo (ex.: 26.04), Debian 13 | **[Instalador .deb](https://github.com/UsielAmaral/usis-tela-via-rede/releases/latest/download/usis-tela-via-rede_0.2.0_all.deb)** |
| Outras distribuições com GNOME 47 ou mais novo (Fedora 41+, Arch, openSUSE Tumbleweed…) | **[AppImage](https://github.com/UsielAmaral/usis-tela-via-rede/releases/latest/download/usis-tela-via-rede-0.2.0-x86_64.AppImage)** |

Para computadores de 64 bits (Intel ou AMD). Todas as versões: [Releases](https://github.com/UsielAmaral/usis-tela-via-rede/releases).

### Ubuntu e Debian (.deb)

1. Baixe o **Instalador .deb**.
2. Abra a pasta **Downloads** e dê dois cliques no arquivo.
3. Clique em **Instalar** e digite sua senha. Os componentes de que ele precisa vêm junto.
4. Abra **Tela via Rede** no menu de aplicativos.

Se o arquivo abrir em outro programa, clique nele com o botão direito, escolha **Abrir com** e selecione a loja de programas.

### Outras distribuições (AppImage)

Sugerimos o **Gear Lever**, um programa gratuito que instala AppImages e os coloca no menu.

1. Abra a loja de programas do seu sistema, procure por **Gear Lever** e instale. Se não encontrar, use a [página dele no Flathub](https://flathub.org/apps/it.mijorus.gearlever).
2. Baixe o **AppImage** do Tela via Rede.
3. Na pasta **Downloads**, clique no arquivo com o botão direito, escolha **Abrir com** e depois **Gear Lever**.
4. Clique em **Desbloquear** e depois em **Mover para o menu das aplicações**.
5. Abra **Tela via Rede** no menu de aplicativos.

O AppImage leva só o programa e usa o que já está no sistema: Python 3 com PyGObject, GTK 4, libadwaita, Avahi e
GStreamer com os plugins base, good, bad, ugly, `pipewire` e `nice`. Se faltar algum, instale pela loja de programas.

### Desinstalar

- **.deb:** abra a loja de programas, procure **Tela via Rede** entre os instalados e clique em remover.
- **AppImage:** abra o Gear Lever, escolha **Tela via Rede** e clique em remover.

## Do que precisa

**Na TV:** o app **FCast Receiver** (gratuito), para a tela abrir sozinha.

- Fire TV / Firestick: procure "FCast Receiver" na Amazon Appstore.
- Android TV / Google TV: procure "FCast Receiver" na Google Play.
- Outras opções e detalhes: [fcast.org](https://fcast.org/).

Sem o FCast Receiver também funciona: abra no navegador da TV o endereço que o PC mostrar.

**No PC:** Linux com GNOME no Wayland e libadwaita 1.6 ou mais nova (Ubuntu 24.10+, Debian 13, Fedora 41+), na mesma rede da TV.
Ubuntu 24.04, Zorin OS 18 e Mint 22 ainda não são suportados: a libadwaita deles é mais antiga.

## Usar

1. Na TV, abra o **FCast Receiver** e deixe-o na tela.
2. No PC, abra o **Tela via Rede**: ele procura as TVs. Escolha a TV na lista e clique em **Transmitir**.
3. Na janela do GNOME, escolha o monitor e clique em **Compartilhar**. A tela e o som abrem na TV.
4. Para parar, clique em **Parar transmissão** ou feche a janela (o player fecha na TV).

**Sem FCast:** escolha **Navegador da TV**. A janela mostra um endereço (ex.: `http://192.168.1.102:8080`). Abra-o no navegador
da TV e clique (ou aperte OK) para entrar em tela cheia e ligar o som.

O som transmitido é o que toca na saída de som padrão do PC.

### Se a TV não abrir

- Deixe o FCast Receiver **aberto na tela** antes de começar. Se ele recebeu um envio em segundo plano,
  trava: force a parada (Configurações > Aplicativos > FCast Receiver > Forçar parada), abra de novo e rode outra vez.
- PC e TV precisam estar na mesma rede (sem "isolamento de clientes" no roteador).
- Firewall no PC: libere a porta TCP 8080 e o UDP do WebRTC para a rede local.

### Opções (variáveis de ambiente)

| Variável | Efeito |
|---|---|
| `TELA_PORTA=8090` | troca a porta HTTP (padrão 8080) |
| `TELA_SEM_SOM=1` | transmite só a imagem |
| `TELA_X264=1` | codifica pela CPU (x264) mesmo com VA-API |
| `TELA_TESTE=1` | usa imagem e som de teste em vez da tela |

Exemplo: `TELA_SEM_SOM=1 usis-tela-via-rede`

## Rodar do código

```bash
git clone https://github.com/UsielAmaral/usis-tela-via-rede.git
cd usis-tela-via-rede
python3 app.py
```

Gerar os pacotes (`dist/`): `empacotamento/construir.sh /caminho/do/appimagetool`
([appimagetool](https://github.com/AppImage/appimagetool/releases)).

## Como funciona

- `portal.py`: pede a captura da tela ao GNOME (xdg-desktop-portal + PipeWire).
- `transmissao.py`: tela → H.264 (VA-API pela GPU se houver; senão x264) e som → Opus → RTP → `webrtcbin` (GStreamer).
- `fcast.py`: acha as TVs por mDNS (`_fcast._tcp`, Avahi pelo D-Bus) e manda o receptor abrir o WHEP do PC (protocolo FCast v3).
- `app.py`: servidor HTTP. `POST /whep` / `DELETE /whep/<id>` para o FCast; `POST /oferta` e `POST /resposta` para o navegador.
- `web/index.html`: receptor do navegador. Reconecta sozinho.

Segurança: atende só IPs de rede privada; exige `application/json` nos POSTs do navegador (bloqueia outros sites);
um receptor por vez (o novo derruba o anterior). Não há senha: qualquer aparelho da rede local pode assistir.

Testado no Ubuntu 26.04 (GNOME Wayland, Intel HD 530) com Fire TV Stick (FCast Receiver 2.1.5 e Silk).

## Licença

[MIT](LICENSE)
