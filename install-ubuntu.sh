#!/usr/bin/env bash
# NeuralDeck installer for Ubuntu (22.04 and newer; Debian works the same).
#
# From a checkout:
#   ./install-ubuntu.sh
# On a machine with nothing on it yet:
#   curl -fsSL https://raw.githubusercontent.com/MuchDevSuchCode/NeuralDeck-Proxy/main/install-ubuntu.sh | bash
#
# What it does, in order:
#   1. installs the system packages that are missing (python3-venv, git,
#      curl, ffmpeg), with sudo, after showing you the command
#   2. fetches the code into ~/NeuralDeck-Proxy, unless it is run from a checkout
#   3. builds a virtual environment in the checkout and installs NeuralDeck there
#   4. adds the `neuraldeck` command to ~/.local/bin
#   5. sets up two services of your own user (no root), started now and
#      at every boot: the dashboard and the proxy
#
# Options:
#   --no-apt       install no system packages; say what is missing and stop
#   --no-service   no services; start it yourself with `neuraldeck up`
#   --no-boot      services, but not started at boot before you sign in
#   --no-link      do not add ~/.local/bin/neuraldeck
#   --dir PATH     where to fetch the code to (default ~/NeuralDeck-Proxy)
#   --update       fetch the newest code, reinstall, restart the services
#   --print-units  print the two service files and change nothing
#   --uninstall    remove the services, the command and the virtual
#                  environment; keeps your settings, chats and models
#   --purge        with --uninstall: also delete the data directory
#   -y, --yes      do not ask before sudo or before deleting
#
# Run it as yourself, not with sudo. Running it again is safe.
set -euo pipefail

REPO="https://github.com/MuchDevSuchCode/NeuralDeck-Proxy.git"
PACKAGES="python3 python3-venv python3-pip git curl ca-certificates ffmpeg"
# The services are <name>.service and <name>-proxy.service. A second copy
# beside the first needs another name, and its own NEURALDECK_HOME and ports.
NAME="${NEURALDECK_SERVICE_NAME:-neuraldeck}"

APT=1 SERVICE=1 BOOT=1 LINK=1 YES=0 MODE=install PURGE=0
DEST="${NEURALDECK_DIR:-$HOME/NeuralDeck-Proxy}"

usage() { sed -n '2,31p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//'; }
while [ $# -gt 0 ]; do
    case "$1" in
        --no-apt)      APT=0 ;;
        --no-service)  SERVICE=0 ;;
        --no-boot)     BOOT=0 ;;
        --no-link)     LINK=0 ;;
        --dir)         DEST="${2:?--dir needs a path}"; shift ;;
        --update)      MODE=update ;;
        --print-units) MODE=units ;;
        --uninstall)   MODE=uninstall ;;
        --purge)       PURGE=1 ;;
        -y|--yes)      YES=1 ;;
        -h|--help)     usage; exit 0 ;;
        *) echo "unknown option: $1 (try --help)" >&2; exit 2 ;;
    esac
    shift
done
case "$DEST" in /*) ;; *) DEST="$PWD/$DEST" ;; esac

if [ -t 1 ]; then C1=$'\033[96m' C2=$'\033[93m' C3=$'\033[91m' C0=$'\033[0m'; else C1="" C2="" C3="" C0=""; fi
say()  { printf '%s==>%s %s\n' "$C1" "$C0" "$*"; }
warn() { printf '%s  ! %s%s\n' "$C2" "$C0" "$*"; }
die()  { printf '%s  x %s%s\n' "$C3" "$C0" "$*" >&2; exit 1; }
# a question is read from the terminal, so it still works under `curl | bash`
ask()  {
    [ "$YES" = 1 ] && return 0
    [ -r /dev/tty ] || return 1
    local a; printf '%s  ? %s%s [y/N] ' "$C2" "$C0" "$1" > /dev/tty; read -r a < /dev/tty || return 1
    case "$a" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

[ "$(id -u)" != 0 ] || die "run this as yourself, not as root or with sudo: it asks for sudo only where it needs it, and everything else belongs to your user"
[ "$PURGE" = 0 ] || [ "$MODE" = uninstall ] || die "--purge only goes with --uninstall"
case "$NAME" in *[!A-Za-z0-9_.-]*|"") die "NEURALDECK_SERVICE_NAME may hold only letters, digits, '.', '_' and '-'" ;; esac

# ── where the code is ─────────────────────────────────────────────────────
# Beside this script when it is run from a checkout; otherwise (piped from
# curl) the place it is fetched to.
SELF="${BASH_SOURCE[0]:-}"
ROOT=""
if [ -n "$SELF" ] && [ -f "$SELF" ]; then
    HERE="$(cd "$(dirname "$SELF")" && pwd)"
    [ -f "$HERE/pyproject.toml" ] && [ -d "$HERE/neuraldeck" ] && ROOT="$HERE"
fi
FETCH=0
if [ -z "$ROOT" ]; then ROOT="$DEST"; FETCH=1; fi
VENV="$ROOT/venv"
VPY="$VENV/bin/python"
UNITS="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
BIN="$HOME/.local/bin"

have_systemd() { command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; }

# ── the two services ──────────────────────────────────────────────────────
unit_env() {
    # services get a bare PATH; add the places a GPU tool or a build may be
    local path="$BIN:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    local d; for d in /opt/rocm/bin /opt/xilinx/xrt/bin /usr/local/cuda/bin /snap/bin; do
        [ -d "$d" ] && path="$path:$d"
    done
    echo "Environment=PATH=$path"
    echo "Environment=PYTHONUNBUFFERED=1"
    # settings given in the environment at install time stay with the services
    local v; for v in $(compgen -e | grep '^NEURALDECK_' | grep -v -e '^NEURALDECK_SERVICE_NAME$' -e '^NEURALDECK_DIR$' || true); do
        printf 'Environment="%s=%s"\n' "$v" "${!v}"
    done
}
unit_deck() { cat <<EOF
[Unit]
Description=NeuralDeck dashboard
Documentation=https://github.com/MuchDevSuchCode/NeuralDeck-Proxy
Wants=$NAME-proxy.service
After=$NAME-proxy.service

[Service]
Type=simple
WorkingDirectory=$ROOT
ExecStart=$VPY -m neuraldeck deck
$(unit_env)
Restart=on-failure
RestartSec=3
SuccessExitStatus=SIGTERM SIGINT
TimeoutStopSec=10
# Only the dashboard is signalled on stop or restart. The model servers it
# launched are in this service's group but take minutes to load, so they
# are left running.
KillMode=process

[Install]
WantedBy=default.target
EOF
}
unit_proxy() { cat <<EOF
[Unit]
Description=NeuralDeck proxy (the address clients use)
Documentation=https://github.com/MuchDevSuchCode/NeuralDeck-Proxy

[Service]
Type=simple
WorkingDirectory=$ROOT
# run as the module: the dashboard finds the proxy by that name
ExecStart=$VPY -m neuraldeck.proxy
$(unit_env)
Restart=on-failure
RestartSec=3
# stopping it from the dashboard should stick; only a crash restarts it
SuccessExitStatus=SIGTERM SIGINT
TimeoutStopSec=10

[Install]
WantedBy=default.target
EOF
}

if [ "$MODE" = units ]; then
    echo "# $UNITS/$NAME.service"; unit_deck; echo
    echo "# $UNITS/$NAME-proxy.service"; unit_proxy
    exit 0
fi

# ── uninstall ─────────────────────────────────────────────────────────────
if [ "$MODE" = uninstall ]; then
    DATA="${NEURALDECK_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/neuraldeck}"
    say "removing NeuralDeck's services, command and virtual environment"
    if have_systemd; then
        for u in "$NAME.service" "$NAME-proxy.service"; do
            if [ -f "$UNITS/$u" ]; then
                systemctl --user disable --now "$u" >/dev/null 2>&1 || true
                rm -f "$UNITS/$u"; echo "    removed $UNITS/$u"
            fi
        done
        systemctl --user daemon-reload || true
    else
        rm -f "$UNITS/$NAME.service" "$UNITS/$NAME-proxy.service"
    fi
    # the command, only if it is the one that points at this checkout
    if [ -f "$BIN/neuraldeck" ] && grep -qF "$ROOT" "$BIN/neuraldeck"; then
        rm -f "$BIN/neuraldeck"; echo "    removed $BIN/neuraldeck"
    fi
    if [ -f "$VENV/pyvenv.cfg" ]; then rm -rf "$VENV"; echo "    removed $VENV"; fi
    warn "model servers that are still running were left alone (see them with: pgrep -a llama-server)"
    if [ "$PURGE" = 1 ]; then
        if [ -d "$DATA" ] && ask "Delete $DATA (settings, accounts, chats, songs, benchmark history)?"; then
            rm -rf "$DATA"; echo "    removed $DATA"
        else
            warn "kept $DATA"
        fi
    else
        say "kept your data in $DATA (add --purge to delete it)"
    fi
    say "kept the code in $ROOT, the system packages, and every model file"
    exit 0
fi

# ── the system ────────────────────────────────────────────────────────────
if [ -r /etc/os-release ]; then
    # read in a subshell: the file sets NAME, VERSION and more
    OS_IDS="$(. /etc/os-release; echo " ${ID:-} ${ID_LIKE:-} ")"
    OS_NAME="$(. /etc/os-release; echo "${PRETTY_NAME:-${ID:-this system}}")"
    case "$OS_IDS" in
        *" ubuntu "*|*" debian "*) say "installing on $OS_NAME" ;;
        *) warn "this is $OS_NAME; the installer is written for Ubuntu and Debian. ./install.sh works anywhere" ;;
    esac
fi

MISSING=""
for p in $PACKAGES; do
    dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q "install ok installed" || MISSING="$MISSING $p"
done
MISSING="${MISSING# }"
if [ -n "$MISSING" ]; then
    command -v apt-get >/dev/null 2>&1 || die "missing: $MISSING, and there is no apt-get here to install them with"
    CMD="sudo apt-get install -y --no-install-recommends $MISSING"
    if [ "$APT" = 0 ]; then
        die "missing system packages. Install them and run this again:  sudo apt-get update && $CMD"
    fi
    command -v sudo >/dev/null 2>&1 || die "missing: $MISSING, and there is no sudo. As root: apt-get install -y $MISSING"
    say "system packages to install: $MISSING"
    ask "Run: sudo apt-get update && $CMD ?" || die "nothing was installed. Run that command yourself, then this installer again"
    sudo apt-get update -qq || warn "apt-get update reported a problem; trying the install anyway"
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends $MISSING \
        || die "apt could not install: $MISSING"
else
    say "system packages are all there"
fi

python3 -c 'import sys; raise SystemExit(0 if sys.version_info[:2] >= (3,10) else 1)' \
    || die "Python $(python3 -c 'import platform; print(platform.python_version())') is too old; NeuralDeck needs 3.10 (Ubuntu 22.04 or newer)"

# ── the code ──────────────────────────────────────────────────────────────
if [ "$FETCH" = 1 ]; then
    if [ -d "$ROOT/.git" ]; then
        say "updating the code in $ROOT"
        git -C "$ROOT" pull --ff-only || warn "could not update $ROOT (local changes?); installing what is there"
    elif [ -e "$ROOT" ] && [ -n "$(ls -A "$ROOT" 2>/dev/null)" ]; then
        die "$ROOT exists and is not a NeuralDeck checkout. Choose another place with --dir"
    else
        say "fetching the code into $ROOT"
        git clone --depth 1 "$REPO" "$ROOT" || die "could not fetch $REPO. Are you online?"
    fi
elif [ "$MODE" = update ]; then
    say "updating the code in $ROOT"
    git -C "$ROOT" pull --ff-only || die "could not update $ROOT. Commit or stash local changes, then try again"
fi
[ -f "$ROOT/pyproject.toml" ] || die "$ROOT does not hold NeuralDeck"

# ── virtual environment and the package ───────────────────────────────────
if [ ! -x "$VPY" ] || ! "$VPY" -m pip --version >/dev/null 2>&1; then
    if [ -f "$VENV/pyvenv.cfg" ]; then say "repairing the virtual environment at $VENV"; CLEAR=1
    else say "creating the virtual environment at $VENV"; CLEAR=""; fi
    python3 -m venv ${CLEAR:+--clear} "$VENV" || die "could not create the virtual environment"
fi
"$VPY" -m pip install --quiet --upgrade pip || warn "could not upgrade pip; continuing"
say "installing NeuralDeck and what it needs (a minute or two the first time)"
PIPLOG="$(mktemp)"
if ! "$VPY" -m pip install -e "$ROOT[hub]" > "$PIPLOG" 2>&1; then
    tail -n 25 "$PIPLOG" >&2; rm -f "$PIPLOG"
    die "the install failed (pip's last lines are above). Are you online?"
fi
rm -f "$PIPLOG"

# ── the command ───────────────────────────────────────────────────────────
if [ "$LINK" = 1 ]; then
    mkdir -p "$BIN"
    cat > "$BIN/neuraldeck" <<LAUNCHER
#!/usr/bin/env bash
# written by install-ubuntu.sh for the checkout at $ROOT
exec "$VPY" -m neuraldeck "\$@"
LAUNCHER
    chmod +x "$BIN/neuraldeck"
    say "added the command $BIN/neuraldeck"
    case ":$PATH:" in *":$BIN:"*) ;; *) warn "$BIN is not on your PATH yet; sign out and in again, or open a new terminal" ;; esac
fi

# ── services ──────────────────────────────────────────────────────────────
cd "$ROOT"
PORT="$("$VPY" -c 'from neuraldeck import config; print(config.DECK_PORT)' 2>/dev/null || echo 8770)"
PPORT="$("$VPY" -c 'from neuraldeck import config; print(config.PROXY_PORT)' 2>/dev/null || echo 8080)"
DATA="$("$VPY" -c 'from neuraldeck import config; print(config.DATA_DIR)' 2>/dev/null || echo "$HOME/.local/share/neuraldeck")"
STARTED=0
if [ "$SERVICE" = 1 ] && ! have_systemd; then
    warn "no systemd session for your user here (a container, or a bare ssh command), so no services were set up"
    SERVICE=0
fi
if [ "$SERVICE" = 1 ]; then
    mkdir -p "$UNITS"
    unit_proxy > "$UNITS/$NAME-proxy.service"
    unit_deck  > "$UNITS/$NAME.service"
    systemctl --user daemon-reload
    systemctl --user enable "$NAME-proxy.service" "$NAME.service" >/dev/null 2>&1
    # restart, not start: an update has to take the place of the old code
    systemctl --user restart "$NAME-proxy.service" "$NAME.service"
    say "services $NAME and $NAME-proxy are set up and started"
    if [ "$BOOT" = 1 ] && [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]; then
        # without this, your services start when you sign in and stop when you sign out
        loginctl enable-linger "$USER" 2>/dev/null \
            || { command -v sudo >/dev/null 2>&1 && ask "Run: sudo loginctl enable-linger $USER  (starts NeuralDeck at boot, before you sign in)?" \
                 && sudo loginctl enable-linger "$USER"; } \
            || warn "NeuralDeck will start when you sign in, not at boot. For boot: sudo loginctl enable-linger $USER"
    fi
    for _ in $(seq 1 40); do
        curl -fsS -o /dev/null "http://127.0.0.1:$PORT/login" 2>/dev/null && { STARTED=1; break; }
        sleep 0.5
    done
    [ "$STARTED" = 1 ] || warn "the dashboard has not answered yet. Look at: journalctl --user -u $NAME -n 50"
fi

# ── what this machine can do ──────────────────────────────────────────────
echo
"$VPY" -m neuraldeck doctor || warn "doctor reported something missing (see above)"
echo
if ls /dev/dri/renderD* >/dev/null 2>&1 && ! id -nG | tr ' ' '\n' | grep -qx render; then
    warn "you are not in the 'render' group, which some GPU drivers need: sudo usermod -aG render,video $USER  (then sign out and in)"
fi
command -v docker >/dev/null 2>&1 || warn "Docker is not installed. It is optional: the chat's code and browser tools and the Kokoro voice use it"

say "NeuralDeck is installed in $ROOT"
if [ "$SERVICE" = 1 ]; then
    echo "    dashboard   http://localhost:$PORT"
    echo "    proxy       http://localhost:$PPORT/v1   (for OpenAI and Anthropic clients)"
    [ -f "$DATA/admin-initial-password.txt" ] \
        && echo "    sign in     as admin, with the password in $DATA/admin-initial-password.txt"
    echo "    restart     systemctl --user restart $NAME $NAME-proxy"
    echo "    logs        journalctl --user -u $NAME -f"
else
    echo "    start it    neuraldeck up --open      (or: $VPY -m neuraldeck up)"
    echo "    dashboard   http://localhost:$PORT once it is running"
fi
echo "    next        Settings → llama-server builds and Model directories, then Launch a model"
echo "    update      $ROOT/install-ubuntu.sh --update"
echo "    remove      $ROOT/install-ubuntu.sh --uninstall"
