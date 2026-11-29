FROM debian:bookworm-slim

ARG UID=1000
ARG GID=1000
ENV LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
	 gawk wget git diffstat unzip texinfo gcc build-essential chrpath socat cpio \
	 python3 python3-pexpect xz-utils debianutils iputils-ping python3-git \
	 python3-jinja2 zstd lz4 file locales libacl1 ca-certificates openssh-client && \
	 sed -i '/en_US.UTF-8 UTF-8/s/^# //' /etc/locale.gen && locale-gen && \
	 groupadd --gid "$GID" builder && useradd --uid "$UID" --gid "$GID" \
	 --create-home --shell /bin/bash builder && rm -rf /var/lib/apt/lists/*
USER builder
WORKDIR /workspace
CMD ["bash"]
