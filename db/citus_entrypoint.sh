#!/bin/sh
# Обгортка entrypoint образу Citus (ролі coord і shard-primary).
# Пише ~/.pgpass користувача postgres з POSTGRES_USER / POSTGRES_PASSWORD: з'єднання між вузлами
# (coordinator і workers, делегування з worker-а, підписки logical replication при переміщенні шардів)
# іде через libpq сервера, а pg_hba образу вимагає пароль для всіх адрес, крім 127.0.0.1.
# pg_dist_authinfo на workers не синхронізується, тому на нього не покладаємось.
set -eu
home=/var/lib/postgresql
printf '*:*:*:%s:%s\n' "${POSTGRES_USER:-postgres}" "${POSTGRES_PASSWORD:-}" > "$home/.pgpass"
chown postgres:postgres "$home/.pgpass"
chmod 600 "$home/.pgpass"
exec docker-entrypoint.sh "$@"
