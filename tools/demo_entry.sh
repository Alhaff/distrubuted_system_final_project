#!/usr/bin/env bash
# Демо: глобальний вхід на ноутбуці, замінник GeoDNS. nginx у podman (мережа хоста), лише 127.0.0.1.
#   tools/demo_entry.sh up|down       ENTRY_DC (dc-a): основний DC, решта запасні
# Роздає ui/ з репозиторію і /ui/config.json ({"dc":"entry", "ctl":true}), /api/ відправляє в ENTRY_DC;
# DC, що не прийняв з'єднання за 1 с або відповів 502/504, позначається мертвим на 10 с і запит іде в
# наступний (повтор безпечний: hold, оплата і повернення з Idempotency-Key, токен черги HMAC з однаковим
# ключем у всіх DC). 503 (SHARD_UNAVAILABLE) не повторюємо: база спільна, інший DC дав би те саме, а
# перебір усіх DC закінчувався б 502 замість відповіді з retry_after_s. /dc/<dc>/... напряму в nginx цього DC (стан у панелі), /prom/ у Prometheus,
# /ctl/ у tools/demo_ctl.py. Це одна машина, тобто сама точка відмови; справжній GeoDNS або anycast її не має.
set -eu
cd "$(dirname "$0")/.."
INVENTORY=${INVENTORY:-deploy/inventory.yml}
PORT=${ENTRY_PORT:-48080}; CTL=${CTL_PORT:-48090}; ENTRY_DC=${ENTRY_DC:-dc-a}
NAME=uz-demo-entry
CONF=${DEMO_STATE:-$HOME/.cache/uz-demo}/entry.conf; mkdir -p "$(dirname "$CONF")"
get() { python3 deploy/plan.py "$INVENTORY" --get "$1" --local; }
key() { echo "$1" | tr a-z- A-Z_; }

if [ "${1:-up}" = down ]; then podman rm -f "$NAME" >/dev/null 2>&1 || true; echo "вхід зупинено"; exit 0; fi

DCS=$(python3 deploy/plan.py "$INVENTORY" --role edge | tr '\n' ' ')
PROM=$(get "$(key "$(python3 deploy/plan.py "$INVENTORY" --role obs | head -1)")_PROMETHEUS_ADDR")
servers=""; edges=""; map=""; seen=""
for dc in $ENTRY_DC $DCS; do
  case " $seen " in *" $dc "*) continue ;; esac; seen="${seen:-} $dc"
  addr=$(get "$(key "$dc")_EDGE_ADDR")
  [ "$dc" = "$ENTRY_DC" ] && b="" || b=" backup"
  servers+="        server $addr max_fails=1 fail_timeout=10s$b;"$'\n'
  edges+="    upstream edge_$dc { server $addr; }"$'\n'
  map+="        $dc edge_$dc;"$'\n'
done

cat > "$CONF" <<EOF
# згенеровано tools/demo_entry.sh, не редагувати
worker_processes 1;
events { worker_connections 1024; }
http {
    include /etc/nginx/mime.types;
    access_log off;
    upstream dcs {
$servers    }
$edges
    map \$proxy_dc \$proxy_dc_upstream {
$map        default edge_$ENTRY_DC;
    }
    server {
        listen 127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_connect_timeout 1s;

        location = / { return 302 /ui/; }
        location = /ui { return 302 /ui/; }
        location = /ui/config.json {
            default_type application/json;
            expires -1;
            return 200 '{"dc":"entry","dcs":"$(echo $DCS | tr ' ' ',')","ctl":true}\n';
        }
        location /ui/ {
            alias /usr/share/nginx/ui/;
            index index.html;
            expires -1;
        }
        location /api/ {
            proxy_pass http://dcs;
            proxy_read_timeout 20s;
            proxy_next_upstream error timeout http_502 http_504 non_idempotent;
            proxy_next_upstream_tries 3;
            add_header X-Entry-Upstream \$upstream_addr always;
        }
        location ~ ^/dc/(?<proxy_dc>[a-z0-9-]+)(?<proxy_path>/healthz|/api/trips/[0-9]+(/wagons/[0-9]+/seats)?)\$ {
            limit_except GET { deny all; }
            proxy_read_timeout 3s;
            proxy_pass http://\$proxy_dc_upstream\$proxy_path;
        }
        location = /prom/api/v1/query {
            limit_except GET { deny all; }
            proxy_read_timeout 3s;
            rewrite ^/prom(/.*)\$ \$1 break;
            proxy_pass http://$PROM;
        }
        location /ctl/ {
            proxy_read_timeout 10s;
            proxy_pass http://127.0.0.1:$CTL;
        }
        location / { return 404; }
    }
}
EOF
podman rm -f "$NAME" >/dev/null 2>&1 || true
podman run -d --name "$NAME" --network host \
  -v "$CONF:/etc/nginx/nginx.conf:ro,Z" -v "$PWD/ui:/usr/share/nginx/ui:ro,z" \
  docker.io/library/nginx:1.27-alpine >/dev/null
sleep 1
podman logs "$NAME" 2>&1 | grep -i 'emerg\|error' && exit 1
echo "вхід: http://127.0.0.1:$PORT/ui/  (основний DC $ENTRY_DC, запасні: решта; кнопки DC: python3 tools/demo_ctl.py)"
