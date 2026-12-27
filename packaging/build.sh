#!/usr/bin/env bash
# Builds the downloadable SuperFlow for Linux (x86_64): one folder with its own Python and
# speech engine, packed twice:
#
#   dist/superflow-VERSION-linux-x86_64.tar.gz   unpack, then run ./install.sh
#   dist/superflow_VERSION_amd64.deb             for Ubuntu, Debian, Pop!_OS and others
#   dist/superflow-VERSION-1.x86_64.rpm          for Fedora and openSUSE (if rpmbuild is installed)
#
# It needs uv (https://docs.astral.sh/uv/), git and dpkg-deb, and runs in the project folder:
#
#   packaging/build.sh
set -euo pipefail

root="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
version="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$root/superflow/__init__.py")"
python_version="${PYTHON_VERSION:-3.12}"
out="${OUT:-$root/dist}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

for tool in uv git dpkg-deb; do
  command -v "$tool" >/dev/null || { echo "Please install $tool first." >&2; exit 1; }
done
[ -n "$version" ] || { echo "No version found in superflow/__init__.py." >&2; exit 1; }

echo "Building SuperFlow $version with Python $python_version ..."
app="$work/superflow"
mkdir -p "$app/bin" "$out"

# A Python of its own, made to be moved to another folder (python-build-standalone, checked by uv).
UV_PYTHON_INSTALL_DIR="$work/pythons" uv python install --no-bin "$python_version"
cp -a "$(find "$work/pythons" -mindepth 1 -maxdepth 1 -type d -name 'cpython-*' | head -1)" "$app/python"
python="$app/python/bin/python3"
rm -f "$app"/python/lib/python3.*/EXTERNALLY-MANAGED

# SuperFlow and the parts it always needs. A copy of the project, so nothing that is not tracked comes along.
git -C "$root" archive --format=tar HEAD | tar -x -C "$work" --one-top-level=source
"$python" -m pip install --quiet --no-cache-dir --no-compile --disable-pip-version-check "$work/source"
rm -f "$app/python/bin/superflow" # It names the build folder. bin/superflow starts SuperFlow.

# Leave out what the app never uses.
for unused in test idlelib tkinter turtledemo ensurepip lib2to3 pydoc_data; do
  rm -rf "$app"/python/lib/python3.*/"$unused"
done
rm -rf "$app"/python/lib/libtcl* "$app"/python/lib/libtk* "$app"/python/lib/tcl* "$app"/python/lib/tk* "$app/python/share"
find "$app/python" -name __pycache__ -prune -exec rm -rf {} +
"$python" -m compileall -q -j 0 "$app/python/lib" >/dev/null || true # Quicker starts.

install -m 755 "$root/packaging/superflow" "$app/bin/superflow"
install -m 755 "$root/packaging/install.sh" "$app/install.sh"
install -m 644 "$root/LICENSE" "$root/README.md" "$app/"
"$app/bin/superflow" --version

# 1. The folder, for every Linux.
tarball="$out/superflow-$version-linux-x86_64.tar.gz"
tar -C "$work" -czf "$tarball" --owner=0 --group=0 superflow

# 2. The Debian package.
deb="$work/deb"
mkdir -p "$deb/DEBIAN" "$deb/opt" "$deb/usr/bin" "$deb/usr/share/applications" \
  "$deb/usr/share/icons/hicolor/scalable/apps" "$deb/usr/lib/udev/rules.d" "$deb/usr/share/doc/superflow"
cp -a "$app" "$deb/opt/superflow"
rm "$deb/opt/superflow/install.sh" # The package manager installs it.
ln -s /opt/superflow/bin/superflow "$deb/usr/bin/superflow"
install -m 644 "$root/packaging/superflow.desktop" "$deb/usr/share/applications/superflow.desktop"
install -m 644 "$root/superflow/icon.svg" "$deb/usr/share/icons/hicolor/scalable/apps/superflow.svg"
install -m 644 "$root/superflow/60-superflow.rules" "$deb/usr/lib/udev/rules.d/60-superflow.rules"
install -m 644 "$root/LICENSE" "$deb/usr/share/doc/superflow/copyright"
size="$(du -sk --exclude=DEBIAN "$deb" | cut -f1)"
sed -e "s/@VERSION@/$version/" -e "s/@SIZE@/$size/" "$root/packaging/deb/control" >"$deb/DEBIAN/control"
install -m 755 "$root/packaging/deb/postinst" "$root/packaging/deb/postrm" "$deb/DEBIAN/"
dpkg-deb --root-owner-group -Zxz --build "$deb" "$out/superflow_${version}_amd64.deb" >/dev/null

built=("$(basename "$tarball")" "superflow_${version}_amd64.deb")

# 3. The RPM package, for Fedora and openSUSE, from the same files. Skipped without rpmbuild.
if command -v rpmbuild >/dev/null; then
  stage="$work/rpm-stage"
  mkdir -p "$stage" "$work/rpm"
  cp -a "$deb/." "$stage/"
  rm -rf "$stage/DEBIAN"
  rpmbuild -bb --quiet "$root/packaging/rpm/superflow.spec" --define "_topdir $work/rpm" \
    --define "version $version" --define "stage $stage"
  cp "$work"/rpm/RPMS/x86_64/superflow-"$version"-1.x86_64.rpm "$out/"
  built+=("superflow-$version-1.x86_64.rpm")
else
  echo "rpmbuild is missing, so there is no .rpm this time." >&2
fi

(cd "$out" && sha256sum "${built[@]}" >"SHA256SUMS-$version")
echo
(cd "$out" && ls -lh "${built[@]}" "SHA256SUMS-$version")
