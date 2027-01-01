#!/usr/bin/env bash
# Installs virtax on this Linux machine and puts the patched vmm in: infra/up.sh PATCHED_VMM
# Steps: https://docs.virtax.dev/setup/install/one-server
# Then: source .virtax/env
set -euo pipefail

patched=$(realpath "$1")
version=${VIRTAX_VERSION:-0.1.30}
pool=${POOL_SIZE:-60GiB}
base=https://storage.googleapis.com/virtax-releases
dir=$PWD/.virtax

fail() { echo "up: $*" >&2; exit 1; }
[ -e /dev/kvm ] || fail "no /dev/kvm: turn virtualization on"
sudo -n true || fail "needs sudo without a password"
printf '6.17\n%s\n' "$(uname -r)" | sort -VC || fail "kernel $(uname -r) is older than 6.17"

# The steps below stop every vmm on this server: only right while none of them runs a machine.
if pgrep -x 'virtax-(worker|vmm)' > /dev/null; then fail "virtax already runs here: this is for a server without it"; fi

mkdir -p "$dir/bin"
cd "$dir"
card=$(ip -j route get 1.1.1.1 | jq -r '.[0].dev')
address=$(ip -j route get 1.1.1.1 | jq -r '.[0].prefsrc')

# The installer reaches every node over SSH, this one included.
mkdir -p -m 700 ~/.ssh
[ -f ~/.ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/id_ed25519
grep -qxFf ~/.ssh/id_ed25519.pub ~/.ssh/authorized_keys 2>/dev/null || cat ~/.ssh/id_ed25519.pub >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
sudo systemctl start ssh
ssh-keyscan -H "$address" >> ~/.ssh/known_hosts 2>/dev/null

for file in virtax-install-linux-x86_64 vx-linux-x86_64.tar.gz SHA256SUMS; do
    curl -fsSLO "$base/releases/$version/$file"
done
grep -E ' (virtax-install-linux-x86_64|vx-linux-x86_64\.tar\.gz)$' SHA256SUMS | sha256sum -c --quiet
install -m 755 virtax-install-linux-x86_64 virtax-install
tar -xzf vx-linux-x86_64.tar.gz -C bin

cat > cluster.toml <<TOML
[release]
url = "$base"
version = "$version"

[cluster]
ssh = "$USER@$address"
at = "$address"
name_servers = ["1.1.1.1", "8.8.8.8"]

[[cluster.ranges]]
name = "ports"
use = "ports"
blocks = ["$address/32"]
only = [{ from = 30000, to = 32767 }]

[[cluster.ranges]]
name = "hosts"
use = "hosts"
blocks = ["$address/32"]

[cluster.worker]
outside = "$card"

[[control]]
name = "ctl-0"

[[worker]]
name = "worker-0"

[worker.storage.pools.local]
file = "/var/lib/virtax/pool.img"
size = "$pool"

[[ingress]]
name = "ingress-0"
addresses = ["$address"]
TOML
./virtax-install up cluster.toml

# The worker starts the vmm that lies beside it. A rename leaves running ones alone.
worker=$(sudo readlink -f "/proc/$(pgrep -xo virtax-worker)/exe")
vmm=$(dirname "$worker")/virtax-vmm
sudo test -x "$vmm" || fail "no virtax-vmm beside $worker"
sudo install -m 755 "$patched" "$vmm.new"
sudo mv "$vmm.new" "$vmm"
sudo install -d -o "$USER" /run/brainmap
# The worker keeps a spare vmm ready, and the spare outlives the worker. This cluster
# is new and has no machine yet, so every vmm that runs now is a spare of the old program.
unit=$(ps -o unit= -p "$(pgrep -xo virtax-worker)" | xargs)
sudo systemctl stop "$unit"
sudo pkill -x virtax-vmm || true
sudo systemctl start "$unit"

cat > env <<ENV
export VIRTAX_API=$address
export VIRTAX_API_KEY=\$(cat "$dir/.virtax-state/api-key")
export PATH="$dir/bin:\$PATH"
ENV
echo "up: ready. Run: source $dir/env"
