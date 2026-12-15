#!/usr/bin/env bash
# Entry point in the Dorado directory of the Rocky installation media.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd -- "$(dirname -- "$0")"
source /etc/os-release
if [[ $EUID != 0 || $ID != rocky || ${VERSION_ID%%.*} != 9 || $(uname -m) != x86_64 || ! -d /run/systemd/system ]]; then
    echo "Run as root after booting Rocky Linux 9 x86_64 from the system disk." >&2
    exit 1
fi
case "${1:-}" in ''|v3|v6) ;; *) echo "Choose v3 or v6." >&2; exit 2;; esac
(( $# <= 1 )) || exit 2

kernel=6.1.194-1.el9.elrepo.x86_64
key=rpms/RPM-GPG-KEY-v2-elrepo.org
sha256sum --quiet -c SHA256SUMS
echo "60789f228816a932251de2a3935f91829245366a465af183a9aa719b7693b494  $key" | sha256sum --check --status
rpm --import "$key"
packages=(rpms/kernel-lt*-"$kernel".rpm)
rpmkeys --checksig "${packages[@]}"
media=$(cd .. && pwd)
if [[ ! -f $media/Minimal/repodata/repomd.xml ]]; then media=/mnt/rocky; fi
repos=()
if [[ -f $media/Minimal/repodata/repomd.xml ]]; then
    repos=(--disablerepo='*' "--repofrompath=rocky-minimal,file://$media/Minimal"
           --enablerepo=rocky-minimal --setopt=rocky-minimal.gpgcheck=1
           --setopt=rocky-minimal.gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-Rocky-9)
fi
DORADO_ROCKY_MEDIA="$media" bash app/deploy/postdeploy-rocky9.sh "$@"

previous=$(grubby --default-kernel)
[[ -s $previous ]] || { echo "Could not identify the current boot entry." >&2; exit 1; }
restore_default() {
    if [[ $(grubby --default-kernel) != "$previous" ]]; then
        grubby --set-default "$previous"
    fi
}
trap restore_default EXIT
dnf -y "${repos[@]}" --setopt=localpkg_gpgcheck=1 install "${packages[@]}" linux-firmware
restore_default
trap - EXIT
depmod "$kernel"
for module in qla2xxx tcm_qla2xxx target_core_file iscsi_target_mod; do
    modinfo -k "$kernel" -F filename "$module"
    modprobe --set-version "$kernel" --show-depends "$module" >/dev/null
done
compgen -G '/usr/lib/firmware/ql2500_fw.bin*' >/dev/null
[[ -s /boot/vmlinuz-$kernel && -s /boot/initramfs-$kernel.img ]]
grubby --info "/boot/vmlinuz-$kernel" | grep '^title='
echo "Dorado and ISP2532 modules installed. For FC, select $kernel in GRUB at boot."
echo "ELRepo kernel-lt requires a compatible Secure Boot policy. See ROCKY.ru.md."
