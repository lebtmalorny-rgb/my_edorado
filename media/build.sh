#!/bin/bash
# Run inside the build image with /project and /source.qcow2 read-only.
set -euo pipefail
cd /work
sha256sum /source.qcow2
echo '9578bcc573f48634a2efbc077e2256bf9c3b29720aac7aeb9632dadf0b1825df  /source.qcow2' | sha256sum -c -
qemu-img check -f qcow2 /source.qcow2
if [ "${1:-}" != --repack ]; then
    qemu-img convert -f qcow2 -O raw /source.qcow2 rocky.raw
    test "$(stat -c %s rocky.raw)" = 10737418240
    sha256sum rocky.raw | cut -d ' ' -f1 > raw.sha256
    zstd -q -f -4 -T3 rocky.raw -o rocky.zst
fi
test -s raw.sha256
test -s rocky.zst
scratch=$(mktemp -d /tmp/dorado.XXXXXXXX)
trap 'rm -rf "$scratch"' EXIT
root=$scratch/initrd
iso=$scratch/iso
version=$(ls /lib/modules)
mkdir -p "$iso/boot/grub" "$iso/dorado" "$root"/{bin,dev,proc,run,sys,sbin,tmp,etc,media,target,usr/bin,usr/sbin,lib/modules}
cp /boot/vmlinuz-"$version" "$iso/boot/vmlinuz"
cp /project/media/grub.cfg "$iso/boot/grub/"
cp /project/media/{init,install} /work/raw.sha256 "$root/"
chmod +x "$root/init" "$root/install"
cp /bin/busybox "$root/bin/"
for name in $(busybox --list); do ln -sf busybox "$root/bin/$name"; done
# On some distributions the list includes busybox itself.
rm -f "$root/bin/busybox"
cp /bin/busybox "$root/bin/"
for tool in kmod lsblk wipefs blkid sgdisk blockdev zstd dd head cmp sha256sum; do
    exe=$(command -v "$tool")
    rm -f "$root/bin/$tool"
    cp -L "$exe" "$root/bin/$tool"
    ldd "$exe" | awk '/=> \// {print $3} /^[[:space:]]*\// {print $1}' | while read -r lib; do
        cp -L --parents "$lib" "$root/"
    done
done
ln -sf kmod "$root/bin/modprobe"
mods="crc32c_generic crc32c_intel virtio_pci virtio_blk virtio_scsi ahci ata_piix sd_mod sr_mod isofs scsi_mod nvme xfs megaraid_sas mpt3sas hpsa xhci_pci ehci_pci uhci_hcd ohci_pci usb_storage uas usbhid hid_generic atkbd i8042"
echo "$mods" > "$root/drivers"
for mod in $mods; do
    modprobe -S "$version" --show-depends "$mod" | awk '/^insmod/ {print $2}'
done | sort -u | while read -r path; do cp --parents "$path" "$root/"; done
cp /lib/modules/"$version"/modules.{builtin,builtin.modinfo,order} "$root/lib/modules/$version/"
depmod -b "$root" "$version"
cd /project
tar --exclude='__pycache__' --exclude='*.pyc' -cf "$iso/dorado/software.tar" dorado deploy
cp /work/rocky.zst "$iso/dorado/"
cd "$iso/dorado"
sha256sum rocky.zst software.tar > "$root/manifest"
cd "$root"
find . -print0 | cpio --null -o -H newc --quiet | gzip -1 > "$iso/boot/init.gz"
cd /work
grub-mkrescue -o /work/dorado.iso -volid DORADOLAB9 "$iso"
xorriso -indev /work/dorado.iso -report_el_torito plain
sha256sum /work/dorado.iso
