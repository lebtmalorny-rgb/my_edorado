#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")/.."

if [[ $EUID != 0 || $# != 2 ]]; then
    echo "Usage: sudo bash deploy/install-monitor-http.sh SERVER_IPV4 CLIENT_IPV4" >&2
    exit 2
fi
server=$1
client=$2
python3 - "$server" "$client" <<'PY'
from ipaddress import IPv4Address
import sys
for value in sys.argv[1:]:
    ip = IPv4Address(value)
    if ip.is_unspecified or ip.is_multicast or ip.is_loopback:
        sys.exit("Use a unicast address on the lab network.")
PY
device=$(ip -o -4 addr show | awk -v wanted="$server" '{split($4,a,"/"); if (a[1] == wanted) print $2}')
if [[ -z "$device" || "$device" == *$'\n'* ]]; then
    echo "Assign $server to one lab interface on Rocky first." >&2
    exit 1
fi
test -f /opt/dorado-lab/dorado/monitor.py
test -s /var/lib/dorado/monitor.password
firewall-cmd --state >/dev/null
if ! zone=$(firewall-cmd --get-zone-of-interface="$device"); then
    zone=$(firewall-cmd --get-default-zone)
fi
rule="rule family=ipv4 source address=$client/32 destination address=$server/32 port port=80 protocol=tcp accept"
unit="dorado-monitor-http@$server.service"
if ! systemctl is-active --quiet "$unit" && ss -Hltn 'sport = :80' | \
        awk -v endpoint="$server:80" '$4 == endpoint || $4 == "*:80" || $4 == "0.0.0.0:80" {used=1} END{exit !used}'; then
    echo "TCP 80 is in use on $server. Check ss -ltnp before enabling the HTTP panel." >&2
    exit 1
fi
# Keep the shared HTTPS web assets unchanged when only enabling the HTTP listener.
for src in dorado/pools.py dorado/performance.py dorado/monitor.py; do
    staged=$(mktemp /opt/dorado-lab/dorado/.monitor-XXXXXXXX)
    trap 'rm -f -- "$staged"' EXIT
    install -m 0644 "$src" "$staged"
    mv -f -- "$staged" "/opt/dorado-lab/$src"
    restorecon "/opt/dorado-lab/$src"
done
install -m 0644 deploy/dorado-monitor-http@.service /etc/systemd/system/
restorecon /etc/systemd/system/dorado-monitor-http@.service
systemctl daemon-reload
systemctl restart "$unit"
curl --noproxy '*' --fail --silent --show-error --retry 5 --retry-connrefused \
    --retry-delay 1 --max-time 4 --output /dev/null "http://$server/"
systemctl is-active --quiet "$unit"
firewall-cmd --zone="$zone" --add-rich-rule="$rule"
firewall-cmd --permanent --zone="$zone" --add-rich-rule="$rule"
systemctl enable "$unit"
echo "Dorado Lab HTTP panel: http://$server/ (client $client)"
