# Sourced by bitbake-mcp from the configured build directory. The MCP server
# runs on the host (its binary needs newer glibc than the Yocto container),
# while BitBake itself runs in the project's Debian 12 host-tools container.

_bitbake_mcp_yocto_root=$(CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P) || return 1
_bitbake_mcp_build_dir=$(pwd -P) || return 1
case "$_bitbake_mcp_build_dir/" in
  "$_bitbake_mcp_yocto_root/"*) ;;
  *) echo "bitbake-mcp: build directory is outside the Yocto workspace: $_bitbake_mcp_build_dir" >&2; return 1 ;;
esac

_bitbake_mcp_hash=$(printf '%s' "$_bitbake_mcp_build_dir" | sha1sum | cut -c1-12)
_bitbake_mcp_image=solovox-yocto-host:scarthgap

_bitbake_mcp_pid_alive() {
  kill -0 "$1" 2>/dev/null || return 1
  state=$(ps -o stat= -p "$1" 2>/dev/null) || return 1
  case "$state" in Z*) return 1 ;; esac
  return 0
}

_bitbake_mcp_run_in_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "bitbake-mcp: docker is required" >&2
    return 127
  fi

  if ! docker image inspect "$_bitbake_mcp_image" >/dev/null 2>&1; then
    docker build --build-arg UID="$(id -u)" --build-arg GID="$(id -g)" \
      -t "$_bitbake_mcp_image" -f "$_bitbake_mcp_yocto_root/docker/Dockerfile" \
      "$_bitbake_mcp_yocto_root/docker" || return $?
  fi

  # Remove only containers whose host wrapper PID is no longer alive. Other
  # bitbake-mcp processes may be using this same build directory.
  while IFS= read -r old; do
    [ -n "$old" ] || continue
    old_pid=${old##*-}
    case "$old_pid" in *[!0-9]*|'') continue ;; esac
    if ! _bitbake_mcp_pid_alive "$old_pid"; then
      docker rm -f "$old" >/dev/null 2>&1 || true
    fi
  done <<EOF
$(docker ps -a --format '{{.Names}}' --filter "name=^bitbake-mcp-${_bitbake_mcp_hash}-")
EOF

  cmd=$1
  shift
  cname="bitbake-mcp-${_bitbake_mcp_hash}-$$"
  wrapper_pid=$$

  # The watchdog is detached from MCP's process group and pipes, so it can
  # clean up the container after cancellation kills the wrapper with SIGKILL.
  setsid bash -c '
    wrapper_pid=$1
    cname=$2
    while kill -0 "$wrapper_pid" 2>/dev/null; do
      state=$(ps -o stat= -p "$wrapper_pid" 2>/dev/null) || break
      case "$state" in Z*) break ;; esac
      sleep 0.2
    done
    docker rm -f "$cname" >/dev/null 2>&1 || true
  ' -- "$wrapper_pid" "$cname" </dev/null >/dev/null 2>&1 &

  ssh_mount_args=""
  if [ -d "$HOME/.ssh" ]; then
    ssh_mount_args="-v $HOME/.ssh:/home/builder/.ssh:ro"
  fi

  docker run --rm --network host -i --name "$cname" $ssh_mount_args \
    -v "$_bitbake_mcp_yocto_root:$_bitbake_mcp_yocto_root" \
    -w "$_bitbake_mcp_yocto_root" "$_bitbake_mcp_image" bash -c '
      set -eu
      root=$1
      build_dir=$2
      command=$3
      shift 3
      cd "$root"
      set +u
      . "$root/poky/oe-init-build-env" "$build_dir" >/dev/null
      set -u
      exec "$command" "$@"
    ' -- "$_bitbake_mcp_yocto_root" "$_bitbake_mcp_build_dir" "$cmd" "$@" </dev/null
  result=$?
  docker rm -f "$cname" >/dev/null 2>&1 || true
  return "$result"
}

bitbake() { _bitbake_mcp_run_in_docker bitbake "$@"; }
devtool() { _bitbake_mcp_run_in_docker devtool "$@"; }
