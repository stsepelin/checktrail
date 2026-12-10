#!/usr/bin/env bash
# The frozen consumer and its observer both use the system Docker socket.
set -euo pipefail

[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
[[ ${RUNNER_OS:-} == Linux && ${RUNNER_ARCH:-} == X64 ]]
[[ ${GITHUB_RUN_ID:-} =~ ^[1-9][0-9]*$ && ${GITHUB_RUN_ATTEMPT:-} =~ ^[1-9][0-9]*$ ]]
source /etc/os-release
[[ $ID == ubuntu && $VERSION_CODENAME == resolute && $(uname -m) == x86_64 ]]
name="checktrail-u14-docker-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
root="/var/lib/$name"
unit="$name.service"
client=(/usr/bin/docker --host unix:///var/run/docker.sock)

case "${1:-}" in
  prepare)
    systemctl is-active --quiet docker.service
    systemctl is-active --quiet docker.socket
    systemctl is-active --quiet containerd.service
    containers=$("${client[@]}" container ls --all --quiet)
    if [[ -n $containers ]]; then
      echo 'Refusing to stop a Docker daemon that owns containers' >&2
      exit 1
    fi
    stock=$("${client[@]}" info --format '{{.ID}} {{.ServerVersion}}')
    temp=$(mktemp -d)
    trap 'rm -rf -- "$temp"' EXIT
    package=docker-ce_28.0.4-1~ubuntu.24.04~noble_amd64.deb
    curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
      --retry 2 --max-time 90 --output "$temp/engine.deb" \
      "https://download.docker.com/linux/ubuntu/dists/noble/pool/stable/amd64/$package"
    (cd "$temp" && echo 'fd13d5ecb1e6019ed7ecb6c10b9df67e21ccac7c99906fc95111e8c43e9f2113  engine.deb' | sha256sum --check)
    for binary in dockerd docker-proxy; do
      dpkg-deb --fsys-tarfile "$temp/engine.deb" | tar -xOf - "./usr/bin/$binary" > "$temp/$binary"
      chmod 0755 "$temp/$binary"
    done
    [[ $("$temp/dockerd" --version) == 'Docker version 28.0.4, build 6430e49' ]]
    namespaces=$(sudo ctr namespaces list --quiet)
    for ns in "$name" "$name-plugins"; do
      if grep -Fxq "$ns" <<< "$namespaces"; then
        echo "Containerd namespace already in use: $ns" >&2
        exit 1
      fi
    done
    sudo mkdir -m 0755 "$root"
    echo 'owned=true' >> "${GITHUB_OUTPUT:?missing step output}"
    # Store the previous daemon identity before touching the socket. An always()
    # step restores it even when the candidate service fails during startup.
    printf '%s\n' "$stock" | sudo tee "$root/stock" >/dev/null
    sudo install -m 0755 "$temp/dockerd" "$temp/docker-proxy" "$root/"
    (cd "$root" && sha256sum --check <<'PINS'
b8644399e73e2c9b32ea3983daf3a9856a483a79196bea10c01977d2b021fe71  dockerd
19a20e25c8d028b60ebbfb75fb8f42bb6f9d61325398874dd58f2a2d8512d573  docker-proxy
PINS
    )
    sudo systemctl stop docker.service docker.socket
    sudo systemd-run --unit="$unit" --property=Type=notify --property=Delegate=yes \
      --property=TimeoutStartSec=45 --property=TimeoutStopSec=45 \
      "$root/dockerd" --host=unix:///var/run/docker.sock --group=docker \
      --data-root="$root/data" --exec-root="/run/$name" --pidfile="/run/$name.pid" \
      --containerd=/run/containerd/containerd.sock --containerd-namespace="$name" \
      --containerd-plugins-namespace="$name-plugins" --storage-driver=overlay2 \
      --userland-proxy-path="$root/docker-proxy"
    [[ $("${client[@]}" info --format '{{.DockerRootDir}} {{.Driver}}') == "$root/data overlay2" ]]
    "${client[@]}" version --format '{{json .}}' > "$temp/version.json"
    "${client[@]}" info --format '{{json .}}' > "$temp/info.json"
    node --input-type=module - "$temp" <<'NODE'
import {readFileSync} from 'node:fs';
import {validateGlibcDockerMetadata} from './scripts/producer-qualification/glibc-seccomp.mjs';
const read = name => JSON.parse(readFileSync(process.argv[2] + '/' + name + '.json'));
console.log(JSON.stringify(validateGlibcDockerMetadata(read('version'), read('info'))));
NODE
    ;;
  restore)
    [[ -e "$root" ]] || exit 0
    if [[ -f "$root/stock" ]]; then
      if [[ $(systemctl show "$unit" --property=LoadState --value) != not-found ]]; then
        sudo systemctl stop "$unit"
      fi
      sudo systemctl start docker.socket docker.service
      [[ $("${client[@]}" info --format '{{.ID}} {{.ServerVersion}}') == "$(sudo cat "$root/stock")" ]]
    fi
    namespaces=$(sudo ctr namespaces list --quiet)
    for ns in "$name" "$name-plugins"; do
      if grep -Fxq "$ns" <<< "$namespaces"; then sudo ctr namespaces remove "$ns"; fi
    done
    sudo rm -rf --one-file-system -- "$root" "/run/$name"
    [[ ! -e $root && ! -e /run/$name && ! -e /run/$name.pid ]]
    ;;
  *) exit 2 ;;
esac
