#!/bin/bash

###########################################
# osTicket Manual Update Script
# Automates updates to non-Docker environments
###########################################

set -e  # Exit on any error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Default values
WEB_ROOT="/var/www/html"
BACKUP_DIR="$HOME/osticket-backup-$(date +%Y%m%d_%H%M%S)"
FULL_BACKUP_ARCHIVE=""
DB_BACKUP=""
WEB_USER="www-data"
WEB_GROUP="www-data"

# Detect OS and set appropriate web user
if [ -f /etc/redhat-release ]; then
    WEB_USER="apache"
    WEB_GROUP="apache"
fi

# Function to apply PHP settings from php.ini file
apply_php_settings() {
    local php_config_file=$1
    local php_ini_source=$2
    
    if [ ! -f "$php_config_file" ]; then
        echo "  ⚠ PHP config file not found: $php_config_file"
        return 1
    fi
    
    if [ ! -f "$php_ini_source" ]; then
        echo "  ⚠ Source php.ini not found: $php_ini_source"
        return 1
    fi
    
    # Backup original php.ini
    cp "$php_config_file" "$php_config_file.backup-$(date +%s)"
    
    # Read settings from php.ini and apply to Apache PHP configuration
    while IFS= read -r line; do
        # Skip empty lines and comments
        [[ -z "$line" || "$line" =~ ^[[:space:]]*\# ]] && continue
        
        if [[ "$line" =~ ^([^=]+)=(.+)$ ]]; then
            setting_name="${BASH_REMATCH[1]}"
            setting_value="${BASH_REMATCH[2]}"
            
            # Escape special characters for sed
            escaped_setting_name=$(echo "$setting_name" | sed 's/[\/&]/\\&/g')
            escaped_setting_value=$(echo "$setting_value" | sed 's/[\/&]/\\&/g')
            
            # Check if setting already exists in php.ini
            if grep -q "^${setting_name}\s*=" "$php_config_file"; then
                # Update existing setting
                sed -i "s/^${escaped_setting_name}\s*=.*/${escaped_setting_name}=${escaped_setting_value}/" "$php_config_file"
                echo "  ✓ Updated: $setting_name = $setting_value"
            else
                # Add new setting if not commented out
                if ! grep -q "^;\s*${setting_name}\s*=" "$php_config_file"; then
                    echo "$setting_name=$setting_value" >> "$php_config_file"
                    echo "  ✓ Added: $setting_name = $setting_value"
                else
                    # Uncomment existing commented setting
                    sed -i "s/^;\s*${escaped_setting_name}\s*=.*;/${escaped_setting_name}=${escaped_setting_value}/" "$php_config_file"
                    echo "  ✓ Uncommented and updated: $setting_name = $setting_value"
                fi
            fi
        fi
    done < "$php_ini_source"
}

# Function to enable Apache rewrite module
enable_apache_rewrite() {
    if command -v a2enmod &> /dev/null; then
        if a2enmod rewrite 2>/dev/null; then
            echo "  ✓ Apache mod_rewrite enabled"
            return 0
        else
            echo "  ⚠ Failed to enable mod_rewrite"
            return 1
        fi
    else
        echo "  ⚠ a2enmod command not found (Apache not installed?)"
        return 1
    fi
}

# Read a define('NAME', 'value') constant from an osTicket config file
get_config_value() {
    local name=$1 file=$2
    sed -n "s/^[[:space:]]*define([[:space:]]*['\"]${name}['\"][[:space:]]*,[[:space:]]*['\"]\(.*\)['\"][[:space:]]*);.*/\1/p" "$file" \
        | head -1 | sed "s/\\\\\(['\\\\]\)/\1/g"
}

# Read the osTicket version from a tree (bootstrap.php THIS_VERSION)
get_tree_version() {
    sed -n "s/.*define('THIS_VERSION',[[:space:]]*'\([^']*\)'.*/\1/p" "$1/bootstrap.php" 2>/dev/null | head -1
}

# Minimum PHP is taken from the osTicket tree being installed
# (include/class.setup.php: $prereq['php']); fall back to 8.2.
get_min_php() {
    sed -n "s/.*'php' => '\([0-9.]*\)'.*/\1/p" "$1/include/class.setup.php" 2>/dev/null | head -1
}

# Make sure the PHP in use still receives security fixes and is up to date.
#  1. The branch must not be past its security end-of-life (EOL table below,
#     from php.net/supported-versions: 2 yrs active + 2 yrs security support).
#  2. Upstream/Docker builds must be on the latest patch release of their
#     branch (looked up on php.net).
#  3. Distro builds (Debian/Ubuntu/RHEL...) backport fixes without changing the
#     version number, so a version compare would be wrong. For those we check
#     that no php package updates are pending instead.
# Returns 1 on a hard failure. Set PHP_PATCH_CHECK=off to skip only this check.
check_php_patched() {
    local php_bin=$1 php_ver=$2
    local branch=${php_ver%.*} eol="" latest="" distro=0 failed=0

    [ "${PHP_PATCH_CHECK:-on}" = "off" ] && { echo "  ⚠ PHP patch-level check disabled (PHP_PATCH_CHECK=off)"; return 0; }

    case "$branch" in
        8.2) eol="2026-12-31" ;;
        8.3) eol="2027-12-31" ;;
        8.4) eol="2028-12-31" ;;
        8.5) eol="2029-12-31" ;;
    esac

    if [ -n "$eol" ]; then
        local today
        today=$(date +%Y-%m-%d)
        if [[ "$today" > "$eol" ]]; then
            echo -e "  ${RED}✗ PHP $branch no longer receives security fixes (ended $eol).${NC}"
            failed=1
        else
            local days=""
            days=$(( ( $(date -d "$eol" +%s 2>/dev/null || echo 0) - $(date -d "$today" +%s 2>/dev/null || echo 0) ) / 86400 ))
            if [ "$days" -gt 0 ] && [ "$days" -le 120 ]; then
                echo -e "  ${YELLOW}⚠ PHP $branch security support ends $eol ($days days). Plan to move to a newer PHP.${NC}"
            else
                echo "  ✓ PHP $branch is still security-supported (until $eol)"
            fi
        fi
    else
        echo -e "  ${YELLOW}⚠ Unknown PHP branch $branch: cannot verify its support status.${NC}"
    fi

    # Distro build? (version string carries a package suffix, or php -v names the distro)
    local real_bin
    real_bin=$(readlink -f "$(command -v "$php_bin")" 2>/dev/null)
    if [[ "$php_ver" =~ [^0-9.] ]] \
            || { command -v dpkg >/dev/null 2>&1 && dpkg -S "$real_bin" >/dev/null 2>&1; } \
            || { command -v rpm >/dev/null 2>&1 && rpm -qf "$real_bin" >/dev/null 2>&1; }; then
        distro=1
    fi

    if [ $distro -eq 1 ]; then
        local pending=""
        if command -v apt-get >/dev/null 2>&1; then
            pending=$(apt-get -s upgrade 2>/dev/null | grep -E '^Inst php' | awk '{print $2}' | tr '\n' ' ')
        elif command -v dnf >/dev/null 2>&1; then
            pending=$(dnf -q check-update 'php*' 2>/dev/null | awk '/^php/ {print $1}' | tr '\n' ' ')
        elif command -v yum >/dev/null 2>&1; then
            pending=$(yum -q check-update 'php*' 2>/dev/null | awk '/^php/ {print $1}' | tr '\n' ' ')
        fi
        if [ -n "$pending" ]; then
            echo -e "  ${RED}✗ PHP security updates are pending from your distribution: $pending${NC}"
            echo "    Install them (apt upgrade / dnf update), restart the web server and re-run."
            failed=1
        else
            echo "  ✓ Distribution PHP build (backported fixes): no pending php package updates"
            echo "    (package lists may be stale - run 'apt update' / 'dnf makecache' first)"
        fi
    else
        latest=$(curl -fsS -m 10 "https://www.php.net/releases/index.php?json&version=$branch" 2>/dev/null \
            | grep -o '"version": *"[^"]*"' | head -1 | cut -d'"' -f4)
        if [ -z "$latest" ]; then
            echo -e "  ${YELLOW}⚠ Could not reach php.net to check the latest patch release; verify $php_ver is current.${NC}"
        elif [ "$(printf '%s\n%s\n' "$php_ver" "$latest" | sort -V | tail -1)" != "$php_ver" ]; then
            echo -e "  ${RED}✗ PHP $php_ver is outdated: the latest $branch release is $latest (may contain security fixes).${NC}"
            echo "    Update PHP to $latest or newer and re-run."
            failed=1
        else
            echo "  ✓ PHP $php_ver is the latest $branch release"
        fi
    fi

    return $failed
}

# Offer to install the PHP extensions the check found missing.
# Usage: offer_install_extensions <php binary> <php version> <ext>...
# Returns 0 when something was installed (the caller checks again), 1 when nothing was done.
offer_install_extensions() {
    local php_bin=$1 php_ver=$2; shift 2
    local v=${php_ver%.*} ext pkgs=() pecl_imap=0 pm="" sudo_cmd=""

    if command -v apt-get >/dev/null 2>&1; then pm=apt
    elif command -v dnf >/dev/null 2>&1; then pm=dnf
    elif command -v yum >/dev/null 2>&1; then pm=yum
    else
        echo "  No supported package manager (apt, dnf, yum) found: install the missing extensions by hand."
        return 1
    fi

    for ext in "$@"; do
        case "$pm:$ext" in
            apt:mysqli)          pkgs+=("php$v-mysql") ;;
            apt:dom|apt:xml)     pkgs+=("php$v-xml") ;;
            apt:imap)            if [ "$(printf '%s\n%s\n' 8.4 "$php_ver" | sort -V | head -1)" = "8.4" ]; then pecl_imap=1; else pkgs+=("php$v-imap"); fi ;;
            apt:apcu)            pkgs+=("php$v-apcu") ;;
            apt:zend\ opcache)   pkgs+=("php$v-opcache") ;;
            apt:json|apt:ctype|apt:iconv|apt:phar) pkgs+=("php$v-common") ;;
            apt:*)               pkgs+=("php$v-$ext") ;;
            *:mysqli)            pkgs+=("php-mysqlnd") ;;
            *:dom|*:xml)         pkgs+=("php-xml") ;;
            *:imap)              if [ "$(printf '%s\n%s\n' 8.4 "$php_ver" | sort -V | head -1)" = "8.4" ]; then pecl_imap=1; else pkgs+=("php-imap"); fi ;;
            *:zip)               pkgs+=("php-pecl-zip") ;;
            *:apcu)              pkgs+=("php-pecl-apcu") ;;
            *:zend\ opcache)     pkgs+=("php-opcache") ;;
            *:json|*:ctype|*:iconv|*:phar) pkgs+=("php-common") ;;
            *:*)                 pkgs+=("php-$ext") ;;
        esac
    done

    echo ""
    echo -e "  ${YELLOW}Missing PHP extensions: $*${NC}"
    [ ${#pkgs[@]} -gt 0 ] && echo "  Packages to install ($pm): $(printf '%s\n' "${pkgs[@]}" | sort -u | tr '\n' ' ')"
    [ $pecl_imap -eq 1 ] && echo "  imap is built with PECL (PHP $v has no imap package): php-pear, php$v-dev, libc-client-dev, libkrb5-dev, libssl-dev"

    # Nobody to answer (cron, pipe): only say what to do
    if [ ! -t 0 ]; then
        echo "  Run the script from a terminal to be asked, or install them yourself."
        return 1
    fi
    if [ "$(id -u)" -ne 0 ]; then
        if command -v sudo >/dev/null 2>&1; then sudo_cmd="sudo"
        else echo "  Not root and no sudo: install them as root, then re-run."; return 1; fi
    fi

    echo -e "${YELLOW}  Install them now? (yes/no):${NC}"
    local answer; read -r answer
    if [ "$answer" != "yes" ]; then
        echo "  Skipped."
        return 1
    fi

    local done_any=0
    if [ "$pm" = apt ]; then
        $sudo_cmd apt-get update -qq || true
        if [ ${#pkgs[@]} -gt 0 ]; then
            local list; list=$(printf '%s\n' "${pkgs[@]}" | sort -u)
            # shellcheck disable=SC2086
            if $sudo_cmd apt-get install -y $list; then done_any=1
            else echo -e "  ${RED}✗ Could not install: $(echo $list)${NC}"; fi
        fi
        if [ $pecl_imap -eq 1 ]; then
            if $sudo_cmd apt-get install -y php-pear "php$v-dev" libc-client-dev libkrb5-dev libssl-dev \
                    && printf '\n\n\n' | $sudo_cmd pecl install imap \
                    && echo extension=imap.so | $sudo_cmd tee "/etc/php/$v/mods-available/imap.ini" >/dev/null \
                    && $sudo_cmd phpenmod -v "$v" imap; then done_any=1
            else echo -e "  ${RED}✗ Could not build imap with PECL${NC} (email fetching from a mailbox stays off)"; fi
        fi
    else
        if [ ${#pkgs[@]} -gt 0 ]; then
            # shellcheck disable=SC2046
            if $sudo_cmd "$pm" install -y $(printf '%s\n' "${pkgs[@]}" | sort -u); then done_any=1
            else echo -e "  ${RED}✗ Could not install the packages${NC}"; fi
        fi
        [ $pecl_imap -eq 1 ] && echo "  imap on PHP $v: build it with PECL ('pecl install imap') after installing php-devel, php-pear and libc-client-devel."
    fi

    [ $done_any -eq 1 ] || return 1

    # Pick the new extensions up: reload whichever PHP/web server is running
    if command -v systemctl >/dev/null 2>&1; then
        local svc
        for svc in apache2 httpd "php$v-fpm" php-fpm; do
            systemctl is-active --quiet "$svc" 2>/dev/null && $sudo_cmd systemctl reload "$svc" 2>/dev/null && echo "  Reloaded $svc"
        done
    fi
    return 0
}

# The staff panel and the support portal are React pages. Their built files (scp/app) are not kept in git:
# the Docker image and the release zip contain them, a plain git checkout does not.
# Make sure they exist and are not older than the sources; offer to build them (Node.js 20.19+ or 22.12+).
# Returns 1 when they are missing and cannot be built. SKIP_FRONTEND_CHECK=1 skips this.
ensure_frontend_built() {
    local root=$1 app="$1/osTicket/upload/scp/app" reason="" newest=""

    [ "${SKIP_FRONTEND_CHECK:-0}" = "1" ] && { echo "  ⚠ Check of the built screens skipped (SKIP_FRONTEND_CHECK=1)"; return 0; }

    if [ ! -f "$app/index.html" ] || [ ! -f "$app/client.html" ]; then
        reason="the built screens (scp/app) are missing"
    elif [ -d "$root/frontend/src" ]; then
        newest=$(find "$root/frontend/src" "$root/frontend/index.html" "$root/frontend/client.html" "$root/frontend/package-lock.json" \
            -type f -newer "$app/index.html" 2>/dev/null | head -1)
        [ -n "$newest" ] && reason="the built screens are older than the sources (changed: ${newest#$root/})"
    fi
    if [ -z "$reason" ]; then
        echo "  ✓ React screens are built"
        return 0
    fi

    echo -e "  ${YELLOW}⚠ $reason${NC}"
    if [ ! -f "$root/frontend/package.json" ]; then
        echo -e "  ${RED}✗ There is no frontend/ folder to build them from.${NC}"
        echo "    Use the release zip from GitHub (it contains the built screens), or a full git checkout."
        return 1
    fi

    local node_ok=0
    if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
        local nv maj min
        nv=$(node -p 'process.versions.node' 2>/dev/null)
        maj=${nv%%.*}; min=${nv#*.}; min=${min%%.*}
        if [ "${maj:-0}" -gt 22 ] || { [ "${maj:-0}" -eq 22 ] && [ "${min:-0}" -ge 12 ]; } || { [ "${maj:-0}" -eq 20 ] && [ "${min:-0}" -ge 19 ]; }; then
            node_ok=1
            echo "  Node.js $nv found"
        else
            echo "  Node.js $nv is too old (20.19+ or 22.12+ is needed)"
        fi
    else
        echo "  Node.js and npm are not installed"
    fi
    if [ $node_ok -ne 1 ]; then
        echo -e "  ${RED}✗ Cannot build the screens here.${NC}"
        echo "    Either download the release zip from GitHub (it contains them and needs no Node.js),"
        echo "    or install Node.js 22 (https://nodejs.org, or NodeSource / nvm) and run this script again."
        return 1
    fi

    if [ ! -t 0 ]; then
        echo "  Build them yourself, then run this script again:"
        echo "    cd $root/frontend && npm ci && npm run build"
        return 1
    fi
    echo -e "${YELLOW}  Build them now (npm ci && npm run build in $root/frontend, takes a minute)? (yes/no):${NC}"
    local answer; read -r answer
    if [ "$answer" != "yes" ]; then
        echo "  Skipped."
        return 1
    fi
    if ! ( cd "$root/frontend" && npm ci && npm run build ); then
        echo -e "  ${RED}✗ The build failed.${NC}"
        return 1
    fi
    if [ ! -f "$app/index.html" ] || [ ! -f "$app/client.html" ]; then
        echo -e "  ${RED}✗ The build finished but $app has no index.html / client.html.${NC}"
        return 1
    fi
    echo "  ✓ React screens built"
    return 0
}

# Verify the PHP that will run osTicket meets the new version's requirements.
# The web server's PHP can differ from the CLI one, so prefer a php binary that
# matches an /etc/php/<ver>/apache2 install, and override with PHP_BIN=/path/php.
# Aborts (return 1) on a hard failure; warnings do not abort.
check_prerequisites() {
    local min_php php_bin="${PHP_BIN:-}" ver d failed=0 missing=()

    min_php=$(get_min_php "$SCRIPT_DIR/osTicket/upload")
    min_php=${min_php:-8.2}

    if [ -z "$php_bin" ]; then
        for d in $(ls -d /etc/php/*/apache2 2>/dev/null | sort -V -r); do
            ver=$(basename "$(dirname "$d")")
            if command -v "php$ver" >/dev/null 2>&1; then php_bin="php$ver"; break; fi
        done
        [ -z "$php_bin" ] && php_bin=$(command -v php || true)
    fi

    if [ -z "$php_bin" ] || ! command -v "$php_bin" >/dev/null 2>&1; then
        echo -e "  ${RED}✗ PHP command-line binary not found${NC} (set PHP_BIN=/path/to/php)"
        return 1
    fi

    local php_ver modules
    php_ver=$("$php_bin" -r 'echo PHP_VERSION;' 2>/dev/null)
    modules=$("$php_bin" -m 2>/dev/null | tr 'A-Z' 'a-z')
    echo "  PHP binary: $php_bin (v$php_ver)"

    if [ "$(printf '%s\n%s\n' "$min_php" "$php_ver" | sort -V | head -1)" != "$min_php" ]; then
        echo -e "  ${RED}✗ PHP $min_php or newer is required (found $php_ver).${NC}"
        echo "    Upgrade PHP first, then re-run this script."
        failed=1
    else
        echo "  ✓ PHP version OK (>= $min_php)"
        case "$php_ver" in
            8.2.*|8.3.*|8.5.*) ;;
            *) echo -e "  ${YELLOW}⚠ This build is tested on PHP 8.3 and 8.5; $php_ver should work but is untested.${NC}" ;;
        esac
        check_php_patched "$php_bin" "$php_ver" || failed=1
    fi

    # Required: osTicket does not run properly without these
    local ext
    for ext in mysqli mbstring json ctype iconv gd xml dom intl; do
        if echo "$modules" | grep -qx "$ext"; then
            echo "  ✓ ext-$ext"
        else
            echo -e "  ${RED}✗ ext-$ext is MISSING (required)${NC}"
            missing+=("$ext")
            failed=1
        fi
    done

    # Recommended: warn only
    for ext in imap phar zip apcu zend\ opcache ldap; do
        if echo "$modules" | grep -qx "$ext"; then
            echo "  ✓ ext-$ext"
        else
            missing+=("$ext")
            case "$ext" in
                imap)  echo -e "  ${YELLOW}⚠ ext-imap missing: email fetching (IMAP/POP3) will not work${NC}"
                       if [ "$(printf '%s\n%s\n' 8.4 "$php_ver" | sort -V | head -1)" = "8.4" ]; then
                           v="${php_ver%.*}"
                           echo "    PHP 8.4 and later no longer ship imap, and there is no php${v}-imap package: it is built with PECL."
                           echo "      Debian/Ubuntu:"
                           echo "        apt install php-pear php${v}-dev libc-client-dev libkrb5-dev libssl-dev"
                           echo "        printf '\\n\\n\\n' | pecl install imap"
                           echo "        echo extension=imap.so > /etc/php/${v}/mods-available/imap.ini && phpenmod -v ${v} imap"
                           echo "      then restart PHP / the web server. Skip this if you do not fetch mail from a mailbox."
                       fi ;;
                phar)  echo -e "  ${YELLOW}⚠ ext-phar missing: plugins and language packs will not load${NC}" ;;
                ldap)  echo -e "  ${YELLOW}⚠ ext-ldap missing: only needed for LDAP/AD authentication${NC}" ;;
                *)     echo -e "  ${YELLOW}⚠ ext-$ext missing (recommended)${NC}" ;;
            esac
        fi
    done

    # Missing extensions: offer to install them, then check again once
    if [ ${#missing[@]} -gt 0 ] && [ -z "${EXT_INSTALL_TRIED:-}" ]; then
        EXT_INSTALL_TRIED=1
        if offer_install_extensions "$php_bin" "$php_ver" "${missing[@]}"; then
            echo ""
            echo "  Checking again..."
            check_prerequisites
            return $?
        fi
    fi

    if [ $failed -ne 0 ]; then
        echo ""
        echo "  Install the missing pieces, e.g. on Debian/Ubuntu:"
        echo "    apt install php-mysql php-mbstring php-gd php-xml php-intl php-imap php-zip php-apcu"
        echo "  and restart the web server. Note the web server may use a different PHP"
        echo "  than the command line; set PHP_BIN to the right binary if so."
        return 1
    fi
    return 0
}

# Install the Apache hardening snippet and enable mod_headers.
# - Debian/Ubuntu: conf-available + a2enconf. RHEL family: /etc/httpd/conf.d.
# - Idempotent: re-running just refreshes the file.
# Also warns about things that would make the .htaccess headers or the php.ini
# settings silently ineffective.
install_apache_hardening() {
    local src="$SCRIPT_DIR/apache/zz-osticket-security.conf"
    if [ ! -f "$src" ]; then
        echo "  ⚠ $src not found, skipping Apache hardening"
        return 0
    fi

    if command -v a2enmod &> /dev/null; then
        a2enmod headers >/dev/null 2>&1 && echo "  ✓ Apache mod_headers enabled" \
            || echo "  ⚠ Could not enable mod_headers (security headers will be skipped)"
    fi

    if [ -d /etc/apache2/conf-available ]; then
        cp "$src" /etc/apache2/conf-available/zz-osticket-security.conf
        if command -v a2enconf &> /dev/null && a2enconf zz-osticket-security >/dev/null 2>&1; then
            echo "  ✓ Installed Apache hardening (ServerTokens Prod, ServerSignature Off)"
        else
            echo "  ⚠ Copied conf but could not enable it: run 'a2enconf zz-osticket-security'"
        fi
    elif [ -d /etc/httpd/conf.d ]; then
        cp "$src" /etc/httpd/conf.d/zz-osticket-security.conf
        echo "  ✓ Installed Apache hardening to /etc/httpd/conf.d/"
    else
        echo "  ⚠ No Apache conf directory found. Add the contents of"
        echo "    $src to your Apache configuration manually."
    fi

    # .htaccess is only honoured when AllowOverride permits it
    local ao
    ao=$(grep -rhs -A12 "<Directory $WEB_ROOT" /etc/apache2 /etc/httpd 2>/dev/null | grep -i AllowOverride | head -1)
    if echo "$ao" | grep -qi 'None'; then
        echo -e "  ${YELLOW}⚠ AllowOverride is 'None' for $WEB_ROOT: the .htaccess security headers"
        echo -e "    and URL rewrites will be ignored. Set 'AllowOverride All' for that directory.${NC}"
    fi

    # PHP-FPM keeps its own php.ini; the merge above only edits Apache ones
    if ls /etc/php/*/fpm/php.ini /etc/php-fpm.d 2>/dev/null | grep -q .; then
        echo -e "  ${YELLOW}⚠ PHP-FPM detected: apply the settings in $SCRIPT_DIR/php.ini to the FPM php.ini too"
        echo -e "    (expose_php, session.cookie_httponly, session.cookie_samesite, session.use_strict_mode).${NC}"
    fi
}

# Dump the osTicket database to $1 (gzip). Credentials come from ost-config.php
# and are passed through a temporary 0600 defaults file, never on the command line.
backup_database() {
    local config=$1 dest=$2
    local host name user pass port=3306 dumpbin defaults

    host=$(get_config_value DBHOST "$config")
    name=$(get_config_value DBNAME "$config")
    user=$(get_config_value DBUSER "$config")
    pass=$(get_config_value DBPASS "$config")

    if [ -z "$host" ] || [ -z "$name" ] || [ -z "$user" ]; then
        echo "  ✗ Could not read database settings from $config"
        return 1
    fi

    host=${host%%,*}                       # first host if several are listed
    if [[ "$host" == *:* ]]; then          # host:port
        port=${host##*:}
        host=${host%%:*}
    fi

    dumpbin=$(command -v mysqldump || command -v mariadb-dump || true)
    if [ -z "$dumpbin" ]; then
        echo "  ✗ mysqldump/mariadb-dump not found (install the MySQL/MariaDB client)"
        return 1
    fi

    defaults=$(mktemp)
    chmod 600 "$defaults"
    {
        echo "[client]"
        echo "user=\"$user\""
        echo "password=\"${pass//\\/\\\\}\""
        echo "host=$host"
        echo "port=$port"
    } > "$defaults"

    local ok=1 out="${dest%.gz}"
    for extra in "--no-tablespaces" ""; do
        if "$dumpbin" --defaults-extra-file="$defaults" --single-transaction \
                --routines --triggers $extra "$name" > "$out" 2>"$out.err"; then
            ok=0
            break
        fi
    done
    rm -f "$defaults"

    if [ $ok -ne 0 ] || ! tail -c 300 "$out" | grep -q "Dump completed"; then
        echo "  ✗ Database dump failed:"
        sed 's/^/      /' "$out.err" | head -5
        rm -f "$out" "$out.err"
        return 1
    fi

    rm -f "$out.err"
    gzip -f "$out"
    chmod 600 "$dest"
    echo "  ✓ Database backed up: $dest ($(du -h "$dest" | cut -f1))"
}

echo -e "${GREEN}======================================${NC}"
echo -e "${GREEN}osTicket Manual Update Script${NC}"
echo -e "${GREEN}======================================${NC}"
echo ""

# Check if running as root
if [ "$EUID" -ne 0 ]; then 
    echo -e "${RED}Error: This script must be run as root or with sudo${NC}"
    exit 1
fi

# Get current script directory
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Check if osTicket/upload exists
if [ ! -d "$SCRIPT_DIR/osTicket/upload" ]; then
    echo -e "${RED}Error: osTicket/upload directory not found!${NC}"
    echo "Make sure you're running this script from the dockerized-osticket directory"
    exit 1
fi

# Find osTicket installations on this server: a folder counts when it has include/ost-config.php.
# Looks in the usual web locations, the folders Apache/nginx serve, and skips this repo's own copy.
# Usage: find_installs   (prints one path per line)
find_installs() {
    local dirs=() d c
    for d in /var/www /srv /opt /usr/share/nginx /usr/local/www "$WEB_ROOT"; do
        [ -d "$d" ] && dirs+=("$d")
    done
    # document roots named in the web server configuration
    for d in $(grep -rhsiE '^[[:space:]]*(DocumentRoot|root)[[:space:]]+' /etc/apache2/sites-enabled /etc/httpd/conf.d /etc/nginx/sites-enabled /etc/nginx/conf.d 2>/dev/null \
            | sed -E 's/^[[:space:]]*(DocumentRoot|root)[[:space:]]+//I; s/[";]//g' | awk '{print $1}'); do
        [ -d "$d" ] && dirs+=("$d")
    done
    {
        for d in "${dirs[@]}"; do
            find "$d" -maxdepth 5 -path '*/include/ost-config.php' 2>/dev/null
        done
    } | sed 's#/include/ost-config.php$##' | while read -r c; do
        c=$(cd "$c" 2>/dev/null && pwd) || continue
        # never offer this repository's own osTicket/upload folder
        [ "$c" = "$SCRIPT_DIR/osTicket/upload" ] && continue
        echo "$c"
    done | sort -u
}

# Pick the web root: a path given as the first argument, else the install found on this server
if [ -n "$1" ]; then
    WEB_ROOT="$1"
else
    INSTALLS=()
    while IFS= read -r line; do [ -n "$line" ] && INSTALLS+=("$line"); done < <(find_installs)
    if [ "${#INSTALLS[@]}" -eq 1 ]; then
        WEB_ROOT="${INSTALLS[0]}"
        echo -e "${GREEN}Found the osTicket installation: $WEB_ROOT${NC}"
        echo -e "${YELLOW}Press Enter to use it, or type another web root directory:${NC}"
        read -r input_web_root
        [ -n "$input_web_root" ] && WEB_ROOT="$input_web_root"
    elif [ "${#INSTALLS[@]}" -gt 1 ]; then
        echo -e "${YELLOW}Several osTicket installations were found:${NC}"
        i=1
        for c in "${INSTALLS[@]}"; do echo "  $i) $c"; i=$((i + 1)); done
        echo -e "${YELLOW}Enter the number to update, or type a web root directory [default: 1]:${NC}"
        read -r input_web_root
        if [ -z "$input_web_root" ]; then
            WEB_ROOT="${INSTALLS[0]}"
        elif [[ "$input_web_root" =~ ^[0-9]+$ ]] && [ "$input_web_root" -ge 1 ] && [ "$input_web_root" -le "${#INSTALLS[@]}" ]; then
            WEB_ROOT="${INSTALLS[$((input_web_root - 1))]}"
        else
            WEB_ROOT="$input_web_root"
        fi
    else
        echo -e "${YELLOW}No existing osTicket installation was found automatically.${NC}"
        echo -e "${YELLOW}Enter web root directory [default: $WEB_ROOT]:${NC}"
        read -r input_web_root
        [ -n "$input_web_root" ] && WEB_ROOT="$input_web_root"
    fi
fi
WEB_ROOT="${WEB_ROOT%/}"
echo "Using web root: $WEB_ROOT"

# Check if web root exists
if [ ! -d "$WEB_ROOT" ]; then
    echo -e "${RED}Error: Web root directory $WEB_ROOT does not exist!${NC}"
    exit 1
fi

# Detect versions
OLD_VERSION=$(get_tree_version "$WEB_ROOT")
NEW_VERSION=$(get_tree_version "$SCRIPT_DIR/osTicket/upload")
echo ""
echo "Installed version : ${OLD_VERSION:-unknown}"
echo "Updating to       : ${NEW_VERSION:-unknown}"
if [ -z "$OLD_VERSION" ] || [ ! -f "$WEB_ROOT/include/ost-config.php" ]; then
    echo -e "${YELLOW}Warning: no existing osTicket installation detected in $WEB_ROOT.${NC}"
fi

# Pre-flight: PHP version and extensions, before anything is touched
echo ""
echo -e "${YELLOW}Checking prerequisites...${NC}"
if ! check_prerequisites; then
    if [ "${SKIP_PHP_CHECK:-0}" = "1" ]; then
        echo -e "${YELLOW}SKIP_PHP_CHECK=1 set: continuing despite failed prerequisites${NC}"
    else
        echo -e "${RED}Prerequisite check failed. Nothing has been changed.${NC}"
        echo "Fix the items above, or re-run with SKIP_PHP_CHECK=1 to override."
        exit 1
    fi
fi

# The built React screens must exist before the old files are removed
echo ""
echo -e "${YELLOW}Checking the React screens...${NC}"
if ! ensure_frontend_built "$SCRIPT_DIR"; then
    echo -e "${RED}The React screens are not available. Nothing has been changed.${NC}"
    exit 1
fi

# Confirm before proceeding
echo ""
echo -e "${YELLOW}This script will:${NC}"
echo "  1. Backup existing osTicket files to: $BACKUP_DIR"
echo "     create a full rollback archive of: $WEB_ROOT"
echo "     and dump the database (read from include/ost-config.php)"
echo "  2. Remove all files from: $WEB_ROOT"
echo "  3. Copy new osTicket files from: $SCRIPT_DIR/osTicket/upload"
echo "  4. Restore configuration, plugins, and images"
echo "  5. Configure PHP settings for optimal performance"
echo "  6. Enable Apache mod_rewrite for API support"
echo "  7. Set file permissions"
echo ""
echo -e "${RED}WARNING: This will delete all files in $WEB_ROOT${NC}"
echo -e "${YELLOW}Do you want to continue? (yes/no):${NC}"
read -r confirm

if [ "$confirm" != "yes" ]; then
    echo "Update cancelled."
    exit 0
fi

echo ""
echo -e "${GREEN}Starting update...${NC}"
echo ""

# Step 1: Create backup directory
echo -e "${YELLOW}[1/7] Creating backup directory...${NC}"
mkdir -p "$BACKUP_DIR"
FULL_BACKUP_ARCHIVE="$BACKUP_DIR/webroot-full-backup.tar.gz"
echo "Backup directory created: $BACKUP_DIR"

# Step 2: Backup existing files
echo -e "${YELLOW}[2/7] Backing up existing osTicket files...${NC}"

echo "  Creating full rollback backup archive..."
if tar -czpf "$FULL_BACKUP_ARCHIVE" -C "$WEB_ROOT" .; then
    echo "  ✓ Full web root backup created: $FULL_BACKUP_ARCHIVE"
else
    echo -e "${RED}Error: Failed to create full rollback backup archive${NC}"
    echo "Aborting to avoid overwrite without recovery backup."
    exit 1
fi

if [ -f "$WEB_ROOT/include/ost-config.php" ]; then
    cp "$WEB_ROOT/include/ost-config.php" "$BACKUP_DIR/"
    echo "  ✓ Backed up ost-config.php"

    # The database is the one thing the file backup cannot restore, and the
    # upgrader changes its schema. Do not continue without a dump.
    echo "  Dumping database..."
    DB_BACKUP="$BACKUP_DIR/database-$(date +%Y%m%d_%H%M%S).sql.gz"
    if ! backup_database "$WEB_ROOT/include/ost-config.php" "$DB_BACKUP"; then
        if [ "${SKIP_DB_BACKUP:-0}" = "1" ]; then
            echo -e "${YELLOW}  ⚠ SKIP_DB_BACKUP=1 set: continuing WITHOUT a database backup${NC}"
            DB_BACKUP=""
        else
            echo -e "${RED}Error: database backup failed. Nothing has been removed.${NC}"
            echo "Fix the problem above, or re-run with SKIP_DB_BACKUP=1 if you have"
            echo "your own database backup."
            exit 1
        fi
    fi
else
    echo "  ⚠ No ost-config.php found (not an update?)"
fi

if [ -d "$WEB_ROOT/include/plugins" ]; then
    cp -r "$WEB_ROOT/include/plugins" "$BACKUP_DIR/"
    echo "  ✓ Backed up plugins/"
else
    echo "  ⚠ No plugins directory found"
fi

if [ -d "$WEB_ROOT/include/i18n" ]; then
    cp -r "$WEB_ROOT/include/i18n" "$BACKUP_DIR/"
    echo "  ✓ Backed up i18n/"
else
    echo "  ⚠ No i18n directory found"
fi

if [ -d "$WEB_ROOT/attachments" ]; then
    cp -r "$WEB_ROOT/attachments" "$BACKUP_DIR/"
    echo "  ✓ Backed up attachments/"
else
    echo "  ⚠ No attachments directory found"
fi

# --- NEW: Backup Images ---
if [ -d "$WEB_ROOT/images" ]; then
    cp -r "$WEB_ROOT/images" "$BACKUP_DIR/"
    echo "  ✓ Backed up images/"
else
    echo "  ⚠ No images directory found"
fi
# ---------------------------

# Step 3: Remove old files
echo -e "${YELLOW}[3/7] Removing old files...${NC}"
rm -rf "${WEB_ROOT:?}"/*
echo "  ✓ Old files removed"

# Step 4: Copy new osTicket files
echo -e "${YELLOW}[4/7] Copying new osTicket files...${NC}"
cp -a "$SCRIPT_DIR/osTicket/upload/." "$WEB_ROOT/"
echo "  ✓ New files copied"

# Step 5: Restore backed-up files
echo -e "${YELLOW}[5/7] Restoring configuration, plugins, and images...${NC}"

if [ -f "$BACKUP_DIR/ost-config.php" ]; then
    cp "$BACKUP_DIR/ost-config.php" "$WEB_ROOT/include/"
    echo "  ✓ Restored ost-config.php"
fi

if [ -d "$BACKUP_DIR/plugins" ]; then
    cp -a "$BACKUP_DIR/plugins/." "$WEB_ROOT/include/plugins/"
    echo "  ✓ Restored plugins/"
fi

if [ -d "$BACKUP_DIR/i18n" ]; then
    cp -a "$BACKUP_DIR/i18n/." "$WEB_ROOT/include/i18n/"
    echo "  ✓ Restored i18n/"
fi

if [ -d "$BACKUP_DIR/attachments" ]; then
    cp -a "$BACKUP_DIR/attachments/." "$WEB_ROOT/attachments/"
    echo "  ✓ Restored attachments/"
fi

# --- NEW: Restore Images ---
if [ -d "$BACKUP_DIR/images" ]; then
    cp -a "$BACKUP_DIR/images/." "$WEB_ROOT/images/"
    echo "  ✓ Restored images/"
fi
# ---------------------------

# Step 6: Configure PHP settings
echo -e "${YELLOW}[6/7] Configuring PHP settings...${NC}"
# Find Apache PHP config files
PHP_CONFIG_FOUND=0
for php_config in /etc/php/*/apache2/php.ini /etc/php.ini /usr/local/etc/php.ini; do
    if [ -f "$php_config" ]; then
        if apply_php_settings "$php_config" "$SCRIPT_DIR/php.ini"; then
            PHP_CONFIG_FOUND=1
        fi
    fi
done

if [ $PHP_CONFIG_FOUND -eq 0 ]; then
    echo "  ⚠ Could not find Apache PHP configuration file"
    echo "    Please manually configure PHP with these settings from $SCRIPT_DIR/php.ini"
fi

# Step 7: Enable Apache rewrite module
echo -e "${YELLOW}[7/7] Enabling Apache mod_rewrite...${NC}"
if enable_apache_rewrite; then
    echo "  ✓ Apache mod_rewrite module enabled for API support"
    install_apache_hardening
    # Restart Apache to apply changes
    if command -v systemctl &> /dev/null; then
        systemctl restart apache2 2>/dev/null || systemctl restart httpd 2>/dev/null || echo "  ⚠ Could not auto-restart Apache, please restart manually"
    elif command -v service &> /dev/null; then
        service apache2 restart 2>/dev/null || service httpd restart 2>/dev/null || echo "  ⚠ Could not auto-restart Apache, please restart manually"
    fi
else
    echo "  ⚠ Apache mod_rewrite may not be properly configured"
fi

# Set permissions
echo -e "${YELLOW}Setting file permissions...${NC}"
chown -R "$WEB_USER:$WEB_GROUP" "$WEB_ROOT"

# Set base permissions for the whole site
chmod -R 755 "$WEB_ROOT"

# Set attachments to writable if it exists
if [ -d "$WEB_ROOT/attachments" ]; then
    chmod -R 770 "$WEB_ROOT/attachments"
fi

if [ -f "$WEB_ROOT/include/ost-config.php" ]; then
    chmod 640 "$WEB_ROOT/include/ost-config.php"
fi

# --- NEW: Fix Image Permissions ---
if [ -d "$WEB_ROOT/images" ]; then
    # Directories must be 755 to be accessible
    find "$WEB_ROOT/images" -type d -exec chmod 755 {} \;
    # Files inside are set to 644
    find "$WEB_ROOT/images" -type f -exec chmod 644 {} \;
    echo "  ✓ Images permissions set (Dirs: 755, Files: 644)"
fi
# ----------------------------------

echo "  ✓ Permissions set (Owner: $WEB_USER:$WEB_GROUP)"

# Final summary
echo ""
echo -e "${GREEN}======================================${NC}"
echo -e "${GREEN}Update Complete!${NC}"
echo -e "${GREEN}======================================${NC}"
echo ""
echo "Backup location: $BACKUP_DIR"
echo "Full rollback backup: $FULL_BACKUP_ARCHIVE"
[ -n "$DB_BACKUP" ] && echo "Database backup: $DB_BACKUP"
echo "Web root: $WEB_ROOT"
echo ""
echo -e "${YELLOW}Next Steps (the files are new, the database is NOT upgraded yet):${NC}"
echo "  1. Open  http://<your-host>/setup/  in a browser and follow the upgrader."
echo "     Until it finishes, the site shows 'offline' - that is expected."
echo "     (If you see 'offline' with no upgrader, check the setup/ folder exists"
echo "      and that include/ost-config.php is writable by the web server.)"
echo "  2. When the upgrader reports success, remove the setup directory:"
echo "       sudo rm -rf \"$WEB_ROOT/setup\""
echo "  3. Log in to the admin panel and verify everything works."
echo ""
echo -e "${YELLOW}Rollback (if needed):${NC}"
echo "  1. Remove current files from web root and restore them:"
echo "       tar -xzpf \"$FULL_BACKUP_ARCHIVE\" -C \"$WEB_ROOT\""
if [ -n "$DB_BACKUP" ]; then
echo "  2. If the upgrader already ran, restore the database too:"
echo "       gunzip -c \"$DB_BACKUP\" | mysql -u <user> -p <database>"
fi
echo ""
echo -e "${GREEN}Update successful!${NC}"