#!/usr/bin/env bash
set -euo pipefail

mkdir -p /var/www/whv2
tar -xzf /tmp/whv2-web.tar.gz -C /var/www/whv2
chown -R www-data:www-data /var/www/whv2
if [ -f /tmp/nginx-whv2.conf ]; then
    mv /tmp/nginx-whv2.conf /etc/nginx/sites-available/whv2.wpglo.net
fi
ln -sfn /etc/nginx/sites-available/whv2.wpglo.net /etc/nginx/sites-enabled/whv2.wpglo.net
nginx -t
systemctl reload nginx
