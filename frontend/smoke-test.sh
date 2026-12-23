#!/usr/bin/env bash
# Starts an image of the frontend and checks that it works, with a stand-in for
# Grafana: frontend/smoke-test.sh IMAGE
set -euo pipefail
image=${1:?usage: smoke-test.sh IMAGE}
name=ssh-radar-smoke-$$
trap 'docker rm -f "$name" "$name-grafana" >/dev/null 2>&1; docker network rm "$name" >/dev/null 2>&1' EXIT
fail() { echo "FAIL: $*" >&2; docker logs "$name" >&2; exit 1; }

docker network create "$name" >/dev/null
docker run -d --name "$name-grafana" --network "$name" --entrypoint sh "$image" -c \
  'printf "server { listen 3000; location / { return 200 \"grafana got \$request_uri\"; } }" >/etc/nginx/conf.d/default.conf && exec nginx -g "daemon off;"' >/dev/null
docker run -d --name "$name" --network "$name" -e "GRAFANA_HOST=$name-grafana" -p 127.0.0.1::80 "$image" >/dev/null
url=http://$(docker port "$name" 80)
for _ in $(seq 20); do curl -fs "$url" >/dev/null && break; sleep 0.5; done

page=$(curl -fsS "$url/") || fail "the page does not answer"
grep -q '<title>SSH Radar</title>' <<<"$page" || fail "it is not our page"
script=$(grep -oE '/assets/[^"]+\.js' <<<"$page")
[ "$(curl -fsS "$url$script" | wc -c)" -gt 50000 ] || fail "$script is missing or too small"
curl -fsS "$url/some/page" | grep -q '<title>SSH Radar</title>' || fail "an unknown address does not show the page"
curl -fsSI "$url/" | grep -qi 'x-content-type-options: nosniff' || fail "the security headers are missing"
[ "$(curl -fsS "$url/grafana/api/health")" = "grafana got /grafana/api/health" ] || fail "Grafana is not reached"
echo "The frontend works"
