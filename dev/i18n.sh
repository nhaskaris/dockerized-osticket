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
    docker cp languages/el.phar "$WEB":/tmp/el.phar
    docker cp languages/custom/el.json "$WEB":/tmp/el.json
    docker cp dev/i18n-merge.php "$WEB":/tmp/i18n-merge.php
    docker exec "$WEB" php -d phar.readonly=0 /tmp/i18n-merge.php /tmp/el.phar /tmp/el.json
    docker cp "$WEB":/tmp/el.phar languages/el.phar
}
case "${1:-check}" in
check)   python3 dev/i18n.py check ;;
build)   python3 dev/i18n.py check --pre-build >/dev/null || { python3 dev/i18n.py check --pre-build | tail -5; echo "Fix the above first."; exit 1; }; build ;;
install) "$0" build
         docker cp languages/el.phar "$WEB":/var/www/html/include/i18n/el.phar
         docker exec "$WEB" chown www-data:www-data /var/www/html/include/i18n/el.phar
         echo "Installed. In Admin > Settings > System, add Greek under Secondary Languages (or set it as primary)." ;;
*) sed -n 2,9p "$0"; exit 1 ;;
esac
