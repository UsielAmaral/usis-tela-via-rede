#!/bin/sh
# Gera dist/*.deb e dist/*.AppImage. Uso: empacotamento/construir.sh [caminho do appimagetool]
set -eu
VERSAO=0.2.1
NOME=usis-tela-via-rede
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
EMP="$RAIZ/empacotamento"
DIST="$RAIZ/dist"
BUILD="$RAIZ/build"
rm -rf "$BUILD" && mkdir -p "$DIST" "$BUILD"

copiar_codigo() {  # $1 = destino
  mkdir -p "$1/web"
  cp "$RAIZ"/app.py "$RAIZ"/fcast.py "$RAIZ"/portal.py "$RAIZ"/transmissao.py "$1/"
  cp "$RAIZ"/web/index.html "$1/web/"
}

# .deb
D="$BUILD/deb"
copiar_codigo "$D/usr/share/$NOME"
install -Dm644 "$EMP/$NOME.desktop" "$D/usr/share/applications/$NOME.desktop"
install -Dm644 "$EMP/$NOME.svg" "$D/usr/share/icons/hicolor/scalable/apps/$NOME.svg"
install -Dm644 "$RAIZ/LICENSE" "$D/usr/share/doc/$NOME/copyright"
mkdir -p "$D/usr/bin" "$D/DEBIAN"
printf '#!/bin/sh\nexec python3 /usr/share/%s/app.py "$@"\n' "$NOME" > "$D/usr/bin/$NOME"
chmod 755 "$D/usr/bin/$NOME"
cat > "$D/DEBIAN/control" <<CTRL
Package: $NOME
Version: $VERSAO
Architecture: all
Maintainer: Usiel Amaral
Depends: python3, python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), gir1.2-gstreamer-1.0, gir1.2-gst-plugins-base-1.0, gir1.2-gst-plugins-bad-1.0, gstreamer1.0-plugins-base, gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-plugins-ugly, gstreamer1.0-nice, gstreamer1.0-pipewire, avahi-daemon, xdg-desktop-portal
Recommends: gstreamer1.0-plugins-extra
Section: video
Priority: optional
Homepage: https://github.com/UsielAmaral/$NOME
Description: Transmite a tela e o som do PC (GNOME Wayland) para a TV
 Acha sozinho a TV com o FCast Receiver (ex.: Firestick) e abre a tela nela,
 por WebRTC (WHEP). Sem FCast, qualquer navegador da rede serve.
CTRL
fakeroot dpkg-deb --build "$D" "$DIST/${NOME}_${VERSAO}_all.deb"

# AppImage
A="$BUILD/$NOME.AppDir"
copiar_codigo "$A/usr/share/$NOME"
cp "$EMP/AppRun" "$A/AppRun"
cp "$EMP/$NOME.desktop" "$EMP/$NOME.svg" "$A/"
TOOL="${1:-appimagetool}"
# --appimage-extract-and-run: roda o appimagetool sem precisar de FUSE
ARCH=x86_64 "$TOOL" --appimage-extract-and-run "$A" "$DIST/$NOME-$VERSAO-x86_64.AppImage"
ls -l "$DIST"
