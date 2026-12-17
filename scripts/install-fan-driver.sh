#!/usr/bin/env bash
# Install the fan and power-mode driver for Sixunited AXB35-02 boards
# (Corsair AI Workstation 300, GMKtec EVO-X2, Bosgame M5, FEVM FA-EX9,
# Peladn YO1, NIMO AI MiniPC) and let the dashboard's user set the fans.
#
#   sudo scripts/install-fan-driver.sh            install or update
#   sudo scripts/install-fan-driver.sh --remove   take it all out again
#
# What it does:
#   * builds github.com/cmetz/ec-su_axb35-linux (a third-party kernel module,
#     pinned to the commit below) through DKMS, so it is rebuilt on kernel updates
#   * loads it now and at every boot
#   * adds a udev rule that gives one group write access to the fan and
#     power-mode files under /sys/class/ec_su_axb35 (root-only otherwise)
set -euo pipefail

REPO="https://github.com/cmetz/ec-su_axb35-linux"
COMMIT="f62c2c2"                       # 2026-08-20, "Reset all fans to AUTO mode before unloading module"
MOD="ec_su_axb35"
VER="1.0-neuraldeck"
SRC="/usr/src/${MOD}-${VER}"
RULE="/etc/udev/rules.d/70-neuraldeck-fans.rules"
HELPER="/usr/local/sbin/neuraldeck-fan-perms"
LOADCONF="/etc/modules-load.d/${MOD}.conf"

die() { echo "error: $*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "run with sudo"

if [ "${1:-}" = "--remove" ]; then
    modprobe -r "$MOD" 2>/dev/null || true      # the driver puts every fan back on automatic as it unloads
    dkms remove "${MOD}/${VER}" --all 2>/dev/null || true
    rm -rf "$SRC" "$RULE" "$HELPER" "$LOADCONF"
    udevadm control --reload 2>/dev/null || true
    echo "Removed the fan driver, its udev rule and its boot entry."
    exit 0
fi

board="$(cat /sys/class/dmi/id/bios_version 2>/dev/null || true)"
case "$board" in
    AXB35*) ;;
    *) die "this is not an AXB35 board (BIOS reports '${board:-nothing}'); the driver writes to controller registers and must not be loaded elsewhere" ;;
esac
if mokutil --sb-state 2>/dev/null | grep -q "SecureBoot enabled"; then
    die "Secure Boot is on, so the module must be signed: use contrib/ubuntu/ in $REPO instead"
fi

OWNER="${SUDO_USER:-}"
[ -n "$OWNER" ] && [ "$OWNER" != root ] || die "run through sudo from the account the dashboard runs as"
GROUP="$(id -gn "$OWNER")"

for tool in git dkms make gcc; do
    command -v "$tool" >/dev/null || die "$tool is missing: apt install git dkms build-essential linux-headers-$(uname -r)"
done
[ -d "/lib/modules/$(uname -r)/build" ] || die "kernel headers are missing: apt install linux-headers-$(uname -r)"

echo "Fetching $REPO at $COMMIT ..."
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git clone -q "$REPO" "$tmp/src"
git -C "$tmp/src" checkout -q "$COMMIT"

dkms remove "${MOD}/${VER}" --all 2>/dev/null || true
rm -rf "$SRC"; mkdir -p "$SRC"
cp -r "$tmp/src/Kbuild" "$tmp/src/Makefile" "$tmp/src/src" "$tmp/src/LICENSE" "$SRC/"
cat > "$SRC/dkms.conf" <<EOF
PACKAGE_NAME="${MOD}"
PACKAGE_VERSION="${VER}"
BUILT_MODULE_NAME[0]="${MOD}"
DEST_MODULE_LOCATION[0]="/updates"
AUTOINSTALL="yes"
EOF

echo "Building and installing the module ..."
dkms add "${MOD}/${VER}"
dkms build "${MOD}/${VER}"
dkms install "${MOD}/${VER}"

# The driver creates its files a moment after the device appears, so the
# helper waits for them instead of trusting the udev event's timing.
cat > "$HELPER" <<EOF
#!/bin/sh
# Written by NeuralDeck's install-fan-driver.sh: group write access to the fan controls.
base=/sys/class/${MOD}
for i in 1 2 3 4 5 6 7 8 9 10; do [ -e "\$base/apu/power_mode" ] && break; sleep 0.3; done
for f in "\$base"/fan*/mode "\$base"/fan*/level "\$base"/fan*/rampup_curve "\$base"/fan*/rampdown_curve "\$base"/apu/power_mode; do
    [ -e "\$f" ] && chgrp ${GROUP} "\$f" && chmod 0664 "\$f"
done
exit 0
EOF
chmod 0755 "$HELPER"
echo "SUBSYSTEM==\"${MOD}\", KERNEL==\"apu\", ACTION==\"add\", RUN+=\"${HELPER}\"" > "$RULE"
udevadm control --reload
echo "$MOD" > "$LOADCONF"

modprobe -r "$MOD" 2>/dev/null || true
modprobe "$MOD"
"$HELPER"

[ -e "/sys/class/${MOD}/fan1/rpm" ] || die "the module loaded but /sys/class/${MOD} did not appear: see 'dmesg | grep -i axb35'"
echo
echo "Done. Fans: $(cat /sys/class/${MOD}/fan1/rpm) / $(cat /sys/class/${MOD}/fan2/rpm) / $(cat /sys/class/${MOD}/fan3/rpm) rpm," \
     "power mode $(cat /sys/class/${MOD}/apu/power_mode)."
echo "Group '${GROUP}' may now set them. Open Settings in the dashboard and look for the Fans panel."
