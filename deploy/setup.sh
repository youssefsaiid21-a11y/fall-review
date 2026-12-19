#!/bin/bash
# Dedicated, fresh Ubuntu 24.04 pilot host only.
set -euo pipefail
cd /opt/fall-review
ip=$1
python3 -c 'import ipaddress,sys; assert ipaddress.IPv4Address(sys.argv[1]).is_global' "$ip"
test -f /etc/fall-review.env
chmod 600 /etc/fall-review.env
host=$(sed -n 's|^PUBLIC_ORIGIN=https://||p' /etc/fall-review.env)
if [ "$host" != "$ip" ]; then
    expected=$(python3 -c 'import sys; print("static."+".".join(reversed(sys.argv[1].split(".")))+".clients.your-server.de")' "$ip")
    test "$host" = "$expected"
    test "$(getent ahostsv4 "$host" | awk 'NR==1{print $1}')" = "$ip"
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3-venv nginx cron libgomp1 libglib2.0-0t64 ca-certificates curl openssl
id -u fall-review >/dev/null 2>&1 || useradd --system --home-dir /var/lib/fall-review --shell /usr/sbin/nologin fall-review
python3 -m venv venv
venv/bin/pip install -q --only-binary=:all: -r deploy/requirements.lock
chmod 755 /opt/fall-review /opt/fall-review/models /opt/fall-review/deploy
chmod 644 deploy/check_stream.py
runuser -u fall-review -- venv/bin/python deploy/check_stream.py
chmod 644 ./fall-alert.mp3 ./*.py ./*.js ./*.html ./*.webmanifest ./*.svg models/pose*.onnx
runuser -u fall-review -- venv/bin/python -c 'from vision import Pose; Pose(); Pose(nano=True); Pose(wide=True); import pilot'
install -m 644 deploy/pilot.service /etc/systemd/system/fall-review.service
systemctl daemon-reload
systemctl enable fall-review.service
systemctl restart fall-review.service
curl --fail --silent --show-error --retry 12 --retry-connrefused --retry-delay 2 http://127.0.0.1:8181/health/ready
python3 -m venv /opt/pilot-certbot
/opt/pilot-certbot/bin/pip install -q 'certbot>=5.4'
mkdir -p /var/www/acme
cat >/etc/nginx/sites-available/fall-http <<'EOF'
server {
    listen 80 default_server;
    server_name _;
    access_log off;
    location ^~ /.well-known/acme-challenge/ { root /var/www/acme; }
    location / { return 404; }
}
EOF
if [ -L /etc/nginx/sites-enabled/default ]; then unlink /etc/nginx/sites-enabled/default; fi
ln -sfn /etc/nginx/sites-available/fall-http /etc/nginx/sites-enabled/fall-http
nginx -t
systemctl enable --now nginx
systemctl reload nginx
/opt/pilot-certbot/bin/certbot certonly --non-interactive --agree-tos --register-unsafely-without-email --cert-name fall-review --preferred-profile shortlived --webroot --webroot-path /var/www/acme --ip-address "$ip"
sed "s/IP_ADDRESS/$ip/g" deploy/nginx.conf >/etc/nginx/sites-available/fall-https
ln -sfn /etc/nginx/sites-available/fall-https /etc/nginx/sites-enabled/fall-https
if [ "$host" != "$ip" ]; then
    /opt/pilot-certbot/bin/certbot certonly --non-interactive --cert-name camera-host --webroot --webroot-path /var/www/acme -d "$host"
    sed -e "s/IP_ADDRESS/$host/g" -e "s|live/fall-review/|live/camera-host/|g" \
        -e '/^limit_req_zone/d' -e 's/ssl default_server/ssl/' deploy/nginx.conf >/etc/nginx/sites-available/camera-host
    ln -sfn /etc/nginx/sites-available/camera-host /etc/nginx/sites-enabled/camera-host
fi
nginx -t
systemctl reload nginx
echo '17 */6 * * * root /opt/pilot-certbot/bin/certbot renew --quiet --deploy-hook "systemctl reload nginx"' >/etc/cron.d/fall-review
systemctl enable --now cron
curl --fail --silent --show-error --retry 5 --retry-all-errors --retry-delay 1 "https://$host/health/ready"
