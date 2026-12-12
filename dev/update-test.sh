#!/bin/bash
# Local test kit for the "new version available" notice (Docker stack only).
#
#   dev/update-test.sh newer    pretend GitHub has a newer release (shows the pop-up)
#   dev/update-test.sh same     pretend you are already up to date
#   dev/update-test.sh broken   pretend GitHub cannot be reached
#   dev/update-test.sh reset    use the real GitHub feed again and forget the cached answer
#
# It serves a fake release file from the web container and points the checker at it
# through the update_feed setting. Then open Settings > System and press "Check now"
# (or just reload any admin page after the cron has run).
set -e
WEB=${WEB_CONTAINER:-osticket-web}
DB=${DB_CONTAINER:-osticket-db}
FEED_URL=http://localhost/update-test-feed.json

sql() { docker exec -i "$DB" sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" osticket' 2>&1 | grep -v "Using a password" || true; }
setcfg() { echo "REPLACE INTO ost_config (namespace,\`key\`,value,updated) VALUES ('core','$1','$2',NOW());" | sql; }
clearcache() { echo "DELETE FROM ost_config WHERE namespace='core' AND \`key\`='update_latest';" | sql; }

case "${1:-}" in
newer|same)
    cur=$(docker exec "$WEB" cat /var/www/html/include/fork-version.txt | tr -d '[:space:]')
    if [ "$1" = newer ]; then tag="v99.0.0"; else tag="v$cur"; fi
    docker exec -i "$WEB" sh -c 'cat > /var/www/html/update-test-feed.json' <<JSON
{"tag_name":"$tag","name":"Test release $tag","html_url":"https://github.com/nhaskaris/dockerized-osticket/releases","published_at":"2026-12-12T09:00:00Z",
 "body":"What's new\n- Example change one\n- Example change two\n- Fixes for the dark theme"}
JSON
    setcfg update_feed "$FEED_URL"; setcfg update_check yes; clearcache
    echo "Feed says $tag (installed: v$cur). Press 'Check now' in Settings > System."
    ;;
broken)
    setcfg update_feed "http://localhost/does-not-exist.json"; setcfg update_check yes; clearcache
    echo "Feed now returns 404. Press 'Check now' to see the error message."
    ;;
reset)
    echo "DELETE FROM ost_config WHERE namespace='core' AND \`key\` IN ('update_feed','update_latest');" | sql
    docker exec "$WEB" rm -f /var/www/html/update-test-feed.json
    echo "Back to the real GitHub feed."
    ;;
*) sed -n 2,11p "$0"; exit 1 ;;
esac
echo "Tip: the pop-up remembers 'Skip' and 'Remind me tomorrow' in the browser. Clear them with:"
echo "  localStorage.removeItem('st-upd-skip'); localStorage.removeItem('st-upd-later')"
