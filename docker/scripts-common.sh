# Shared by update.sh and migrate-to-docker.sh. Expects REPO, ENV_FILE and a dc() function (docker compose).

env_get() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'$/\1/"; }
env_set() {
    local tmp="$ENV_FILE.tmp"
    { grep -v "^$1=" "$ENV_FILE" 2>/dev/null; echo "$1=$2"; } > "$tmp"
    cat "$tmp" > "$ENV_FILE"; rm -f "$tmp"
}
rand() { openssl rand -base64 48 | tr -dc 'A-Za-z0-9' | head -c "${1:-32}"; }

host_of() { printf '%s' "$1" | sed -E 's#^[a-zA-Z]+://##; s#[/?].*##; s#:[0-9]+$##'; }
is_local_host() { case "$1" in localhost|127.0.0.1|'[::1]'|*.localhost) return 0 ;; *) return 1 ;; esac; }
allowed_hosts() {   # helpdesk_url -> the value for BACKEND_ALLOWED_HOSTS
    local host; host=$(host_of "$1")
    if [ -z "$host" ] || is_local_host "$host"; then echo "localhost,127.0.0.1"; else echo "$host,localhost,127.0.0.1"; fi
}

readable_sources() {   # the containers run without root: a strict umask on the host must not hide the code from them
    (cd "$REPO" && git ls-files >/dev/null 2>&1) || return 0
    (cd "$REPO" && git ls-files -z | xargs -0 chmod go+rX &&
        git ls-files | awk -F/ '{p=""; for (i=1; i<NF; i++) { p=p (i>1?"/":"") $i; print p }}' | sort -u | tr '\n' '\0' | xargs -0 chmod go+rx)
}

# Attachments kept in a folder by the PHP plugin: the new backend reads them with its storage-fs plugin.
install_folder_storage() {
    dc run --rm -T --no-deps -v "$REPO/backend/plugins/storage-fs:/bundled/storage-fs:ro" backend \
        python manage.py plugin /bundled/storage-fs --set path=/var/www/html/attachments
}

# What the administrator still has to know after moving from PHP. Needs a sql() function (one statement, plain output).
switch_notes() {   # SITE_URL TABLE_PREFIX
    local url=${1%/} p=$2 ids
    ids=$(sql "SELECT i.id FROM ${p}plugin_instance i JOIN ${p}plugin q ON q.id=i.plugin_id WHERE q.name='Oauth2 Client' AND q.isactive=1" | tr '\n' ' ')
    if [ -n "${ids// /}" ]; then
        echo "  • Single sign-on: add the new callback address at the provider (Keycloak: Valid redirect URIs):"
        local i; for i in $ids; do echo "      agents: $url/api/v1/auth/external/$i/callback"; echo "      users:  $url/api/v1/portal/auth/$i/callback"; done
    fi
    local plugins; plugins=$(sql "SELECT name FROM ${p}plugin WHERE isactive=1 AND name NOT IN ('Oauth2 Client','LDAP Authentication and Lookup') AND name NOT IN ('Cloudflare Turnstile','Help Desk Audit','Password Management Policies','Project Head Collaborator Sync') AND name NOT LIKE '%ile%ystem%' AND name NOT LIKE '%on the filesystem%'" | tr '\n' ',')
    [ -n "$plugins" ] && echo "  • PHP plugins do not run any more: ${plugins%,}. Install the new versions under Admin Panel > Plugins (backend/plugins/)."
    echo "  • Two-factor sign-in is off unless an agent turns it on under My Profile. To require it: Admin Panel > Settings > Agents."
    echo "  • Mail piping and cron jobs of the old site are not used any more: mail is fetched over IMAP/POP by the mail container."
}
