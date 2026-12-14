#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
install -d /opt/dorado-lab/dorado /usr/local/sbin /etc/modules-load.d /etc/modprobe.d
install -m 0644 dorado/*.py /opt/dorado-lab/dorado/
install -d /opt/dorado-lab/dorado/web
install -m 0644 dorado/web/* /opt/dorado-lab/dorado/web/
install -m 0755 deploy/dorado-lab /usr/local/sbin/
install -m 0644 deploy/dorado-lab.service /etc/systemd/system/
install -d -m 0700 /var/lib/dorado
install -d /etc/systemd/system/multi-user.target.wants
ln -sfn ../dorado-lab.service /etc/systemd/system/multi-user.target.wants/dorado-lab.service
install -m 0644 deploy/dorado-monitor.service /etc/systemd/system/
ln -sfn ../dorado-monitor.service /etc/systemd/system/multi-user.target.wants/dorado-monitor.service
