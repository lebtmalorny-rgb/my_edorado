#!/usr/bin/env bash
# Build on Linux with xorriso, isomd5sum and GNU coreutils.
set -euo pipefail

if [[ $# != 3 ]]; then
    echo "Usage: $0 Rocky-9.9-x86_64-minimal.iso ELREPO_RPM_DIR OUTPUT.iso" >&2
    exit 2
fi
base=$(realpath -e "$1")
packages=$(realpath -e "$2")
output=$(realpath -m "$3")
project=$(cd "$(dirname "$0")/.." && pwd)
[[ ! -e $output ]] || { echo "Output already exists: $output" >&2; exit 1; }

echo "56772c6c07464ea8e55b64cb5ec2448d16e1b4673b8041678dacfd540131401c  $base" | sha256sum --check
(cd "$packages" && sha256sum -c "$project/media/rocky-fc-rpms.sha256")

work=$(mktemp -d "$(dirname "$output")/.rocky-fc.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
kit=$work/Dorado
mkdir -p "$kit/app/dorado/web" "$kit/app/deploy" "$kit/rpms" "$kit/docs"
cp "$project"/dorado/*.py "$kit/app/dorado/"
cp "$project"/dorado/web/* "$kit/app/dorado/web/"
cp "$project"/deploy/{install.sh,postdeploy-rocky9.sh,dorado-lab,dorado-lab.service,dorado-monitor.service,dorado-monitor-https.conf} "$kit/app/deploy/"
cp "$project"/deploy/{container-entry,data.conf,dorado.conf.example,fc.example.json,iscsi.example.json} "$kit/app/deploy/"
cp "$project/deploy/install-fc-rocky9.sh" "$kit/install.sh"
cp "$project/docs/ROCKY.ru.md" "$kit/"
cp "$project"/docs/{*.md,IMAGES.sha256} "$kit/docs/"
while read -r checksum file; do
    cp "$packages/$file" "$kit/rpms/"
done < "$project/media/rocky-fc-rpms.sha256"
(cd "$kit" && find . -type f ! -name SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
xorriso -indev "$base" -outdev "$work/result.iso" -boot_image any replay -map "$kit" /Dorado -commit -end
implantisomd5 --force --supported-iso "$work/result.iso"
checkisomd5 "$work/result.iso"
ln -- "$work/result.iso" "$output"
sha256sum "$output"
