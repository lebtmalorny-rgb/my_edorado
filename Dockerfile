FROM quay.io/rockylinux/rockylinux:9
WORKDIR /opt/dorado-lab
RUN python3 -c "import ssl" && openssl version && install -d -m 0700 -o 10001 -g 10001 /var/lib/dorado
COPY dorado ./dorado
COPY deploy/container-entry /usr/local/bin/dorado-entry
RUN chmod 0755 /usr/local/bin/dorado-entry
USER 10001:10001
VOLUME ["/var/lib/dorado"]
EXPOSE 8088 8443
ENTRYPOINT ["/usr/local/bin/dorado-entry"]
CMD ["serve"]
