#!/bin/sh
# Writes the nginx rules for the optional TRUSTED_PROXIES and STAFF_ALLOWED_IPS settings of .env.
conf=/etc/nginx/conf.d/00-access.conf

# prints the entries of a list, one per line; fails when the list is empty or an entry is not an address or range
addresses() {
    list=$(printf '%s' "$2" | tr -s ', \t\r\n' '\n' | sed '/^$/d')
    [ -n "$list" ] || { echo "$1 is wrong: no address in it" >&2; return 1; }
    for entry in $list; do
        printf 'pid /tmp/check.pid; events {} http { geo $x { default 0; %s 1; } }\n' "$entry" > /tmp/check.conf
        if ! printf '%s' "$entry" | grep -Eq '^[0-9A-Fa-f:.]+(/[1-9][0-9]{0,2})?$' \
                || ! nginx -t -q -c /tmp/check.conf 2>/dev/null; then
            echo "$1 is wrong: '$entry' is not an IP address or CIDR range" >&2
            return 1
        fi
    done
    printf '%s\n' "$list"
}

proxies="" staff="" staff_default=1
if [ -n "${OST_TRUSTED_PROXIES:-}" ]; then
    if proxies=$(addresses TRUSTED_PROXIES "$OST_TRUSTED_PROXIES"); then
        echo "Visitor address and HTTPS taken from the headers of:" $proxies
    else
        proxies=""
        echo "TRUSTED_PROXIES not applied" >&2
    fi
fi
if [ -n "${OST_STAFF_ALLOWED_IPS:-}" ]; then
    staff_default=0
    if staff=$(addresses STAFF_ALLOWED_IPS "$OST_STAFF_ALLOWED_IPS"); then
        echo "Staff pages and staff API only from:" $staff
    else
        staff=""
        echo "Staff pages are closed to everyone until STAFF_ALLOWED_IPS is corrected in .env" >&2
    fi
fi
rm -f /tmp/check.conf

{
    for p in $proxies; do echo "set_real_ip_from $p;"; done
    [ -z "$proxies" ] || printf 'real_ip_header X-Forwarded-For;\nreal_ip_recursive on;\n'

    # was the request sent by a trusted proxy (the address before real_ip replaced it)
    echo 'geo $realip_remote_addr $ost_from_proxy {'
    echo '    default 0;'
    for p in $proxies; do echo "    $p 1;"; done
    echo '}'
    echo 'map "$ost_from_proxy:$http_x_forwarded_proto" $ost_seen_proto { default $scheme; "~*^1:https$" https; }'

    echo 'geo $ost_staff {'
    echo "    default $staff_default;"
    for s in $staff; do echo "    $s 1;"; done
    echo '}'
    # the staff side: /scp and the staff API. The files under scp/app and the portal API are for everyone.
    cat <<'MAP'
map "$ost_staff:$uri" $ost_refused {
    default 0;
    ~^0:/scp/app/(index\.html)?$ 1;
    ~^0:/scp/app/ 0;
    # only a redirect to the sign-in screen; migrate-to-docker.sh recognises the site by it
    ~^0:/scp/login\.php$ 0;
    ~^0:/scp(/|$) 1;
    ~^0:/api/v1/portal/ 0;
    ~^0:/api/v1(/|$) 1;
}
MAP
} > "$conf"
