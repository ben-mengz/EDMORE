#!/usr/bin/env bash
# Microscopy Hackathon 3 on Linux, with one command and no installer:
#
#   curl -fsSL https://raw.githubusercontent.com/ben-mengz/EDMORE/hackathon/run-linux.sh | bash
#
# The first run downloads the source, a pinned Node.js and Electron, builds the app's payload and starts the app; the
# app then installs its own Python (the twins, the MCP servers, the challenges' packages) on first start, as the Mac
# and Windows installers do. Later runs update the source and start the app again in seconds.
#
# Settings (environment variables):
#   EDMORE_HOME     where the source and tools go       (default ~/.local/share/microscopy-hackathon-3)
#   EDMORE_REPO     git repository                      (default https://github.com/ben-mengz/EDMORE.git)
#   EDMORE_BRANCH   branch                              (default hackathon, the frozen hackathon version)
#   EDMORE_UPDATE=0 do not pull the source on start
#   EDMORE_NO_SANDBOX=1  start Electron with --no-sandbox (set automatically where the kernel forbids its sandbox)
# Run from inside a checkout (./run-linux.sh), it uses that checkout instead of cloning.
# Remove everything:  rm -rf ~/.local/share/microscopy-hackathon-3 "$HOME/.config/Microscopy Hackathon 3"
set -euo pipefail

say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mError:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = Linux ] || die "this script is for Linux. Mac and Windows users: use the installer from the GitHub release."
case "$(uname -m)" in
  x86_64|amd64) target=linux-x64 ;;
  aarch64|arm64) target=linux-arm64 ;;
  *) die "unsupported CPU $(uname -m) (x86_64 and arm64 are supported)." ;;
esac
for tool in git curl tar sha256sum; do
  command -v "$tool" >/dev/null || die "'$tool' is missing. Install it first, e.g. sudo apt install git curl tar coreutils"
done

home=${EDMORE_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/microscopy-hackathon-3}
mkdir -p "$home"

# Source: the checkout this script sits in, else a clone under $home/src (updated on every run).
here=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); fi
if [ -n "$here" ] && [ -f "$here/desktop/main.mjs" ]; then
  src=$here
else
  src=$home/src
  repo=${EDMORE_REPO:-https://github.com/ben-mengz/EDMORE.git}
  branch=${EDMORE_BRANCH:-hackathon}
  if [ ! -d "$src/.git" ]; then
    say "Downloading the source ($repo, $branch)"
    rm -rf "$src"
    git clone --depth 1 --branch "$branch" "$repo" "$src"
  elif [ "${EDMORE_UPDATE:-1}" != 0 ]; then
    say "Updating the source"
    if ! { git -C "$src" fetch --depth 1 origin "$branch" && git -C "$src" reset --hard FETCH_HEAD; }; then
      echo "   (update failed, starting the version already here)"
    fi
  fi
fi
desktop=$src/desktop
[ -f "$desktop/runtime/tools.json" ] || die "$desktop does not look like the hackathon app's source."

# Node.js: the version the app itself bundles (desktop/runtime/tools.json), checked against its sha256.
tools_json=$desktop/runtime/tools.json
node_version=$(grep -m1 '"version"' "$tools_json" | sed 's/.*"version": *"\([^"]*\)".*/\1/')
block=$(sed -n "/\"$target\"/,/}/p" "$tools_json" | head -4)
node_file=$(printf '%s\n' "$block" | grep '"file"' | sed 's/.*"file": *"\([^"]*\)".*/\1/')
node_sha=$(printf '%s\n' "$block" | grep '"sha256"' | sed 's/.*"sha256": *"\([^"]*\)".*/\1/')
[ -n "$node_file" ] && [ -n "$node_sha" ] || die "no Node.js entry for $target in $tools_json"
node_dir=$home/node-v$node_version
if [ ! -x "$node_dir/bin/node" ]; then
  say "Downloading Node.js $node_version"
  # prepare-payload.mjs looks for the same file in desktop/.tool-cache, so it is downloaded once.
  mkdir -p "$desktop/.tool-cache"
  archive=$desktop/.tool-cache/$node_file
  if ! echo "$node_sha  $archive" | sha256sum -c --status 2>/dev/null; then
    curl -fL --retry 3 -o "$archive.part" "https://nodejs.org/dist/v$node_version/$node_file"
    echo "$node_sha  $archive.part" | sha256sum -c --status || die "Node.js download failed its checksum."
    mv "$archive.part" "$archive"
  fi
  rm -rf "$node_dir.part" && mkdir -p "$node_dir.part"
  tar -xzf "$archive" -C "$node_dir.part" --strip-components=1
  rm -rf "$node_dir" && mv "$node_dir.part" "$node_dir"
fi
export PATH="$node_dir/bin:$PATH"
cd "$desktop"

# Electron and the panel's packages, again only when package-lock.json changed.
lock_sum=$(sha256sum package-lock.json | cut -d' ' -f1)
if [ ! -x node_modules/.bin/electron ] || [ "$(cat node_modules/.edmore-lock 2>/dev/null)" != "$lock_sum" ]; then
  say "Installing Electron (one time, ~100 MB)"
  npm ci --no-audit --no-fund --no-update-notifier
  echo "$lock_sum" > node_modules/.edmore-lock
fi
# Electron 44 downloads its binary on demand rather than in a postinstall script: fetch it now, with progress.
if [ ! -x node_modules/electron/dist/electron ]; then
  say "Downloading the Electron binary"
  node node_modules/electron/install.js
fi
[ -x node_modules/electron/dist/electron ] || die "the Electron download failed; run the command again."

# The payload (assistant client, both twins, pinned uv and pnpm), rebuilt when the source changed.
rev=$(git -C "$src" rev-parse HEAD 2>/dev/null || echo unknown)
if [ ! -f payload/manifest.json ] || [ "$(cat payload/.edmore-rev 2>/dev/null)" != "$rev" ] || [ "${EDMORE_REBUILD:-0}" = 1 ]; then
  say "Preparing the app (twins, assistant, tools)"
  node scripts/prepare-payload.mjs --target "$target"
  echo "$rev" > payload/.edmore-rev
fi

# Electron's shared libraries: name the missing ones instead of failing with a bare loader error.
missing=$(ldd node_modules/electron/dist/electron 2>/dev/null | awk '/not found/ {print $1}' | tr '\n' ' ')
if [ -n "$missing" ]; then
  die "Electron needs these system libraries: $missing
On Debian/Ubuntu: sudo apt install libnss3 libgtk-3-0 libgbm1 libasound2t64 libxss1 libxtst6 libatk-bridge2.0-0 libdrm2
(on Ubuntu 22.04 and older the last package is libasound2). Fedora: sudo dnf install nss gtk3 mesa-libgbm alsa-lib libXScrnSaver libXtst"
fi
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
  die "no desktop display found. Run this in a desktop session (or over ssh -X)."
fi

# Chromium's sandbox needs unprivileged user namespaces (Ubuntu 23.10+ forbids them to unconfined apps through
# AppArmor) or a setuid chrome-sandbox. Without either, Electron cannot start, so the sandbox is turned off.
flags=()
sandbox=node_modules/electron/dist/chrome-sandbox
if [ "${EDMORE_NO_SANDBOX:-0}" = 1 ] || [ "$(id -u)" = 0 ]; then
  flags+=(--no-sandbox)
elif [ ! -u "$sandbox" ] || [ "$(stat -c %u "$sandbox")" != 0 ]; then
  if [ "$(cat /proc/sys/kernel/apparmor_restrict_unprivileged_userns 2>/dev/null || echo 0)" = 1 ] \
     || [ "$(cat /proc/sys/kernel/unprivileged_userns_clone 2>/dev/null || echo 1)" = 0 ] \
     || ! unshare --user --map-root-user true 2>/dev/null; then
    flags+=(--no-sandbox)
  fi
fi

# The assistant runs skill scripts in a sandboxed shell: bubblewrap, or a Landlock kernel. Without either it refuses.
command -v bwrap >/dev/null || echo "   Note: install bubblewrap (sudo apt install bubblewrap) so the assistant can run skill scripts."

say "Starting Microscopy Hackathon 3 (the first start installs the app's Python, a few minutes)"
export EDMORE_DESKTOP_PAYLOAD_ROOT=$desktop
exec node_modules/.bin/electron . "${flags[@]}" "$@"
