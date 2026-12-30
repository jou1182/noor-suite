#!/bin/sh
# Runs in the host's namespaces (one-shot). Adds ONE nginx site and its certificate.
# Backup first; any failure removes only what this script added and reloads nginx.
set -eu
NAME=noor.joutricks.cfd
SRC=${1:?site file}
AVAIL=/etc/nginx/sites-available/$NAME
ENABLED=/etc/nginx/sites-enabled/$NAME
TS=$(date +%Y%m%d-%H%M%S)
mkdir -p /root/noor-backups
tar czf /root/noor-backups/nginx-$TS.tgz -C /etc nginx
echo "backup: /root/noor-backups/nginx-$TS.tgz"
IP=$(getent ahostsv4 "$NAME" | awk 'NR==1{print $1}')
echo "dns: $NAME -> ${IP:-none}"
[ "$IP" = "179.61.219.157" ] || { echo "stop: DNS not pointing here yet, nothing changed"; exit 3; }
rollback() { rm -f "$ENABLED" "$AVAIL"; nginx -t && systemctl reload nginx; echo "rolled back"; }
[ -e "$AVAIL" ] && { echo "stop: $AVAIL already exists, nothing changed"; exit 4; }
cp "$SRC" "$AVAIL"
ln -s "$AVAIL" "$ENABLED"
nginx -t || { rollback; exit 5; }
systemctl reload nginx
certbot --nginx -d "$NAME" --non-interactive --redirect --keep-until-expiring || { rollback; exit 6; }
nginx -t && systemctl reload nginx
echo "ok: https://$NAME"
