#!/bin/sh
# S10: перезавантаження nginx при зміні таблиці маршрутів (services/router пише /etc/nginx/routes/*).
# Виконується образом nginx з /docker-entrypoint.d/ до старту nginx і лишає фоновий цикл: раз на
# ROUTES_WATCH_S (1 с) рахує md5 файлів і робить nginx -s reload лише при зміні (і лише якщо nginx -t OK).
# Reload плавний: старі workers дообслуговують поточні запити, нові беруть нову таблицю.
# Чому не auth_request до router на кожен запит: +1 підзапит на кожен hold і оплату і router на критичному
# шляху; таблиця міняється рідко (failover, перенесення шардів), тож reload дешевший.
DIR=/etc/nginx/routes
sum() { cat "$DIR"/trips*.map "$DIR"/upstreams*.conf 2>/dev/null | md5sum | cut -d' ' -f1; }
(
  last=$(sum)
  while sleep "${ROUTES_WATCH_S:-1}"; do
    cur=$(sum)
    [ "$cur" = "$last" ] && continue
    if nginx -t -q 2>/dev/null; then
      nginx -s reload && echo "routes-watch: таблиця маршрутів змінилась, nginx -s reload ($(grep -c ';' "$DIR"/trips.map 2>/dev/null) рейсів)"
      last=$cur
    else
      echo "routes-watch: nginx -t не пройшов, reload пропущено" >&2
      last=$cur
    fi
  done
) &
echo "routes-watch: стежу за $DIR"
