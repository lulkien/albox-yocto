#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
IMAGE=solovox-yocto-host:scarthgap

command -v docker >/dev/null 2>&1 || { echo "docker is required for the documented host container" >&2; exit 127; }
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
	docker build --build-arg UID="$(id -u)" --build-arg GID="$(id -g)" \
		-t "$IMAGE" -f "$ROOT/docker/Dockerfile" "$ROOT/docker"
fi
if [ "$#" -eq 0 ]; then set -- bash; fi
ssh_mount_args=""
if [ -d "$HOME/.ssh" ]; then
	ssh_mount_args="-v $HOME/.ssh:/home/builder/.ssh:ro"
fi
tty_flag=-i
if [ -t 0 ] && [ -t 1 ]; then tty_flag=-it; fi
exec docker run --rm --network host $ssh_mount_args "$tty_flag" -v "$ROOT:$ROOT" -w "$ROOT" "$IMAGE" "$@"
