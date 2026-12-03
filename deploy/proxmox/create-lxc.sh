#!/usr/bin/env bash
# Create a Debian 12 LXC on a Proxmox VE host and install Tincture in it.
# Run on the PVE host (e.g. pve1) as root:
#
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/grioghar/tincture/main/deploy/proxmox/create-lxc.sh)"
#
# Override any default with environment variables, e.g.
#   CTID=150 STORAGE=local-zfs BRIDGE=vmbr1 IP=192.168.1.50/24 GW=192.168.1.1 \
#   NAMESERVER="192.168.1.53" SEARCHDOMAIN=home.example.com bash create-lxc.sh
set -euo pipefail

CTID="${CTID:-$(pvesh get /cluster/nextid)}"
HOSTNAME="${CT_HOSTNAME:-tincture}"
STORAGE="${STORAGE:-local-lvm}"          # where the root disk lives
TEMPLATE_STORAGE="${TEMPLATE_STORAGE:-local}"
DISK_GB="${DISK_GB:-8}"                  # audio is kept briefly; raise if you keep a lot
CORES="${CORES:-2}"
MEMORY="${MEMORY:-1024}"
BRIDGE="${BRIDGE:-vmbr0}"
IP="${IP:-dhcp}"                         # or a CIDR like 192.168.1.50/24
GW="${GW:-}"
VLAN="${VLAN:-}"
NAMESERVER="${NAMESERVER:-}"             # e.g. "192.168.1.53 192.168.1.54" (default: host's)
SEARCHDOMAIN="${SEARCHDOMAIN:-}"         # e.g. home.example.com
TAGS="${TAGS:-tincture}"                 # Proxmox tags, ;-separated
INSTALL_URL="${INSTALL_URL:-https://raw.githubusercontent.com/grioghar/tincture/main/deploy/lxc/install.sh}"

command -v pct >/dev/null || { echo "Run this on a Proxmox VE host." >&2; exit 1; }

echo "==> Finding the Debian 12 template"
pveam update >/dev/null
TEMPLATE=$(pveam available --section system | awk '/debian-12-standard/ {print $2}' | sort -V | tail -1)
[ -n "$TEMPLATE" ] || { echo "No debian-12-standard template found." >&2; exit 1; }
if ! pveam list "$TEMPLATE_STORAGE" | grep -q "$TEMPLATE"; then
  pveam download "$TEMPLATE_STORAGE" "$TEMPLATE"
fi

NET="name=eth0,bridge=${BRIDGE},ip=${IP}"
[ -n "$GW" ] && NET="${NET},gw=${GW}"
[ -n "$VLAN" ] && NET="${NET},tag=${VLAN}"

EXTRA=()
[ -n "$NAMESERVER" ] && EXTRA+=(--nameserver "$NAMESERVER")
[ -n "$SEARCHDOMAIN" ] && EXTRA+=(--searchdomain "$SEARCHDOMAIN")
[ -n "$TAGS" ] && EXTRA+=(--tags "$TAGS")

if pct status "$CTID" >/dev/null 2>&1; then
  echo "CT ${CTID} already exists; pick another CTID." >&2; exit 1
fi

echo "==> Creating CT ${CTID} (${HOSTNAME})"
pct create "$CTID" "${TEMPLATE_STORAGE}:vztmpl/${TEMPLATE}" \
  --hostname "$HOSTNAME" \
  --cores "$CORES" --memory "$MEMORY" --swap 512 \
  --rootfs "${STORAGE}:${DISK_GB}" \
  --net0 "$NET" \
  --unprivileged 1 --features nesting=1 \
  --onboot 1 --start 1 \
  "${EXTRA[@]}" \
  --description "Tincture: extract audio from social media posts. https://github.com/grioghar/tincture"

echo "==> Waiting for the network"
for _ in $(seq 1 30); do
  pct exec "$CTID" -- getent hosts github.com >/dev/null 2>&1 && break
  sleep 2
done

echo "==> Installing Tincture inside CT ${CTID}"
pct exec "$CTID" -- env LC_ALL=C.UTF-8 LANG=C.UTF-8 bash -c "apt-get update -qq && apt-get install -y -qq curl ca-certificates >/dev/null"
pct exec "$CTID" -- env LC_ALL=C.UTF-8 LANG=C.UTF-8 bash -c "curl -fsSL '$INSTALL_URL' | bash"

echo
echo "Done. Point tincture.grio.co at this container through your reverse proxy (port 8080)."
echo "To upgrade later:  pct exec ${CTID} -- bash /opt/tincture/deploy/lxc/install.sh"
