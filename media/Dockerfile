FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get -o Acquire::Retries=3 update && \
    apt-get install -y --no-install-recommends \
        ca-certificates xorriso mtools grub-pc-bin grub-efi-amd64-bin grub-common \
        busybox-static gdisk fdisk kmod zstd cpio file xz-utils qemu-utils
RUN cd /tmp && apt-get download "$(apt-cache depends linux-image-amd64 | awk '/Depends: linux-image-[0-9]/{print $2;exit}')" && \
    dpkg-deb -x linux-image-*.deb /tmp/kernel && \
    cp /tmp/kernel/boot/vmlinuz-* /boot/ && cp -a /tmp/kernel/lib/modules /lib/ && \
    rm -rf /tmp/kernel && depmod "$(ls /lib/modules)" && \
    rm -f linux-image-*.deb && rm -rf /var/lib/apt/lists/*
WORKDIR /work
