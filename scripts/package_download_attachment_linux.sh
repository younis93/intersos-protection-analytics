#!/bin/sh
set -eu

version=${1:?Pass a semantic package version}
if ! printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$'; then
    printf '%s\n' 'Invalid package version.' >&2
    exit 1
fi
cd "$(dirname "$0")/.."
architecture=$(dpkg --print-architecture)
python_minor=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
python_next=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor + 1}")')
. /etc/os-release
suite=${VERSION_CODENAME:?Debian release codename is required}
package=intersos-download-attachment
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
root="$stage/package"
app="$root/opt/intersos-download-attachment"
mkdir -p "$root/DEBIAN" "$root/usr/bin" "$root/usr/share/applications" "$root/usr/share/icons/hicolor/256x256/apps" "$app/backend"

npm ci --prefix frontend
npm exec --prefix frontend -- vite build --config frontend/vite.download-attachment.config.js
cp -R packaging-temp/download-attachment/frontend "$app/download-attachment-ui"
cp download_attachment_launcher.py download_attachment_linux.py desktop_window_controller.py windows_window_frame.py "$app/"
for module in __init__ version updater process_launch file_security legal_download_api legal_download_http legal_download_import legal_download_queue legal_attachment_compression legal_attachment_unlock; do
    cp "backend/$module.py" "$app/backend/"
done
printf '%s\n' "$version" > "$app/app-version.txt"
python3 -m venv "$stage/build-env"
grep -E '^(fastapi|uvicorn|openpyxl|python-multipart|pywebview|cryptography|pypdf[=]|msoffcrypto-tool|olefile|Pillow|pillow-heif)' backend/requirements.txt > "$stage/requirements.txt"
"$stage/build-env/bin/python" -m pip install --disable-pip-version-check --no-compile --target "$app/vendor" -r "$stage/requirements.txt"

cat > "$root/usr/bin/$package" <<'EOF'
#!/bin/sh
app=/opt/intersos-download-attachment
PYTHONPATH="$app/vendor" exec /usr/bin/python3 "$app/download_attachment_launcher.py" "$@"
EOF
chmod 755 "$root/usr/bin/$package"

cat > "$root/DEBIAN/control" <<EOF
Package: $package
Version: $version
Architecture: $architecture
Maintainer: Download Attachment <noreply@github.com>
Section: utils
Priority: optional
Depends: python3 (>= $python_minor), python3 (<< $python_next), python3-gi, gir1.2-gtk-3.0, gir1.2-webkit2-4.1, xdg-utils, ca-certificates
Recommends: libjpeg-turbo-progs
Description: Download Attachment desktop app
 Download attachments from CSV and Excel files and manage the queue locally.
EOF
cat > "$root/usr/share/applications/$package.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Download Attachment
Exec=$package
Icon=$package
Terminal=false
Categories=Utility;
EOF
cp frontend/download-attachment/download-attachment.png "$root/usr/share/icons/hicolor/256x256/apps/$package.png"
mkdir -p release/chromeos
dpkg-deb --root-owner-group --build "$root" "release/chromeos/${package}_${version}_${suite}_${architecture}.deb"
