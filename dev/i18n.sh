#!/bin/bash
# Greek (and English) translations for the texts this fork adds.
#
#   dev/i18n.sh check     find texts that have no Greek translation yet
#   dev/i18n.sh build     merge languages/custom/el.json into languages/el.phar
#   dev/i18n.sh install   build, then copy the pack into the local Docker site
#
# Edit languages/custom/el.json (English text -> Greek text), then run build.
# On the real site copy languages/el.phar to include/i18n/el.phar.
set -e
cd "$(dirname "$0")/.."
WEB=${WEB_CONTAINER:-osticket-web}
build() {
    # not docker cp: it cannot write to the container's in-memory /tmp
    put() { docker exec -i "$WEB" sh -c "cat > $2" < "$1"; }
    put languages/el.phar /tmp/el.phar
    put languages/custom/el.json /tmp/el.json
    put dev/i18n-merge.php /tmp/i18n-merge.php
    docker exec "$WEB" php -d phar.readonly=0 /tmp/i18n-merge.php /tmp/el.phar /tmp/el.json
    docker exec "$WEB" cat /tmp/el.phar > languages/el.phar.new && mv languages/el.phar.new languages/el.phar
}
case "${1:-check}" in
check)   python3 dev/i18n.py check ;;
build)   python3 dev/i18n.py check --pre-build >/dev/null || { python3 dev/i18n.py check --pre-build | tail -5; echo "Fix the above first."; exit 1; }; build ;;
install) "$0" build
         if ! docker cp languages/el.phar "$WEB":/var/www/html/include/i18n/el.phar 2>/dev/null; then
             echo "The container is read-only: run 'docker compose up -d --build' to install the pack."; exit 0
         fi
         docker exec "$WEB" chown www-data:www-data /var/www/html/include/i18n/el.phar
         echo "Installed. In Admin > Settings > System, add Greek under Secondary Languages (or set it as primary)." ;;
*) sed -n 2,9p "$0"; exit 1 ;;
esac
