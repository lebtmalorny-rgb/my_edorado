#!/usr/bin/env bash
# Install the lab on a Rocky system booted from its own disk.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd -- "$(dirname -- "$0")/.."

profile=${1:-}
if (( $# > 1 )) || [[ -n "$profile" && "$profile" != v3 && "$profile" != v6 ]]; then
    echo "Usage: sudo bash deploy/postdeploy-rocky9.sh [v3|v6]" >&2
    exit 2
fi
source /etc/os-release
if [[ $EUID != 0 || $ID != rocky || ${VERSION_ID%%.*} != 9 || $(uname -m) != x86_64 ]]; then
    echo "Run as root on Rocky Linux 9 x86_64." >&2
    exit 1
fi
if [[ ! -d /run/systemd/system ]]; then
    echo "Boot the installed Rocky system and run this script there." >&2
    exit 1
fi

state=/var/lib/dorado
if [[ -e "$state/config.json" && -n "$profile" ]]; then
    echo "An array configuration already exists. Omit the profile to reinstall, or change it in the UI." >&2
    exit 1
fi
missing=()
for package in python3 openssl NetworkManager iproute policycoreutils; do
    if ! rpm -q --quiet "$package"; then
        missing+=("$package")
    fi
done
if ! command -v curl >/dev/null; then
    missing+=(curl)
fi
if (( ${#missing[@]} )); then
    repos=()
    media=${DORADO_ROCKY_MEDIA:-/mnt/rocky}
    for name in Minimal BaseOS AppStream; do
        [[ -f $media/$name/repodata/repomd.xml ]] || continue
        repos+=("--repofrompath=media-$name,file://$media/$name"
                "--enablerepo=media-$name" "--setopt=media-$name.gpgcheck=1"
                "--setopt=media-$name.gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-Rocky-9")
    done
    if (( ${#repos[@]} )); then repos=(--disablerepo='*' "${repos[@]}"); fi
    dnf -y "${repos[@]}" install "${missing[@]}"
fi
if [[ -e "$state/config.json" ]] && ! python3 -c 'import json,sys; sys.exit(json.load(open(sys.argv[1]))["mode"] != "sim")' "$state/config.json"; then
    echo "Existing storage configuration requires a maintenance window. See docs/INSTALL.ru.md." >&2
    exit 1
fi
sh deploy/install.sh
https_conf=/etc/systemd/system/dorado-monitor.service.d/10-https.conf
install -D -m 0644 deploy/dorado-monitor-https.conf "$https_conf"
restorecon -RF /opt/dorado-lab /usr/local/sbin/dorado-lab "$state" \
    /etc/systemd/system/dorado-lab.service /etc/systemd/system/dorado-monitor.service \
    "${https_conf%/*}"
systemctl daemon-reload
if [[ -n "$profile" ]]; then
    /usr/local/sbin/dorado-lab init --profile "$profile"
fi
systemctl enable dorado-lab.service dorado-monitor.service
systemctl restart dorado-lab.service dorado-monitor.service
if ! curl --noproxy '*' --fail --silent --retry 15 --retry-connrefused \
    --retry-delay 1 --max-time 4 --cacert "$state/cert.pem" https://127.0.0.1/ >/dev/null; then
    echo "HTTPS check on port 443 failed. Check systemctl cat dorado-monitor and journalctl -u dorado-monitor -b." >&2
    exit 1
fi
/usr/local/sbin/dorado-lab status >/dev/null
systemctl is-active dorado-lab.service dorado-monitor.service
echo "Dorado Lab UI: https://<management-IP>/ (TCP 443)."
echo "See ROCKY.ru.md to allow your workstation through firewalld."
