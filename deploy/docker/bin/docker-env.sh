# Підключається обгортками podman і podman-compose. Якщо ~/.docker/config.json має credsStore (Docker Desktop:
# docker-credential-desktop через gpg/pass), pull публічних образів падає "error getting credentials".
# Тоді беремо окремий DOCKER_CONFIG без credsStore з тими самими cli-plugins (compose, buildx).
if [ -z "${DOCKER_CONFIG:-}" ] && grep -q '"credsStore"' "$HOME/.docker/config.json" 2>/dev/null; then
  export DOCKER_CONFIG="${XDG_CACHE_HOME:-$HOME/.cache}/uz-docker"
  if [ ! -f "$DOCKER_CONFIG/config.json" ]; then
    mkdir -p "$DOCKER_CONFIG" && echo '{}' > "$DOCKER_CONFIG/config.json"
    [ -d "$HOME/.docker/cli-plugins" ] && ln -sfn "$HOME/.docker/cli-plugins" "$DOCKER_CONFIG/cli-plugins"
  fi
fi
