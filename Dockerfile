# Stage 1: build the React staff screens (output goes to osTicket/upload/scp/app)
FROM node:24-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN mkdir -p /src/osTicket/upload && npm run build

# Stage 2: the helpdesk
FROM php:8.5.14-apache-bookworm

# Install system dependencies
RUN apt-get update && apt-get install -y \
    libicu-dev \
    libpng-dev \
    libjpeg-dev \
    libfreetype6-dev \
    libxml2-dev \
    libzip-dev \
    libonig-dev \
    libc-client-dev \
    libkrb5-dev \
    libssl-dev \
    libldap2-dev \
    unzip \
    git \
    cron \
    && rm -rf /var/lib/apt/lists/*

RUN docker-php-ext-configure gd --with-freetype --with-jpeg \
    && docker-php-ext-configure ldap --with-libdir=lib/$(uname -m)-linux-gnu/ \
    && docker-php-ext-install -j$(nproc) \
        intl \
        mysqli \
        pdo_mysql \
        gd \
        bcmath \
        mbstring \
        xml \
        zip \
        ldap

# APCu, and IMAP (removed from core PHP in 8.4, so it comes from PECL; the defaults build it with SSL and Kerberos).
# OPcache is part of PHP itself since 8.5, nothing to install.
RUN pecl install apcu && docker-php-ext-enable apcu
RUN printf '\n\n\n' | pecl install imap && docker-php-ext-enable imap

# Enable Apache Rewrite Module
RUN a2enmod rewrite

# Security headers (.htaccess) and server hardening (version hiding)
RUN a2enmod headers
COPY apache/zz-osticket-security.conf /etc/apache2/conf-available/zz-osticket-security.conf
RUN a2enconf zz-osticket-security
COPY apache/zz-osticket-logs.conf /etc/apache2/conf-available/zz-osticket-logs.conf
RUN a2enconf zz-osticket-logs
COPY apache/zz-osticket-uploads.conf /etc/apache2/conf-available/zz-osticket-uploads.conf
RUN a2enconf zz-osticket-uploads
RUN a2enmod remoteip
COPY apache/zz-osticket-access.conf /etc/apache2/conf-available/zz-osticket-access.conf
RUN a2enconf zz-osticket-access

# Configure Apache to allow .htaccess overrides
RUN sed -i '/<Directory \/var\/www\/>/,/<\/Directory>/{s/AllowOverride None/AllowOverride All/}' /etc/apache2/apache2.conf

# Install Gettext extension
RUN docker-php-ext-install gettext

# Scheduled tasks (the cron daemon is started by the entrypoint)
COPY --chmod=0644 cron/osticket /etc/cron.d/osticket

# Permissions and entrypoint
COPY docker-entrypoint.sh /usr/local/bin/
COPY docker/addresses.php docker/check-addresses.php docker/set-trusted-proxies.php /usr/local/lib/osticket/
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# Copy PHP configuration
COPY php.ini /usr/local/etc/php/
COPY php-docker.ini /usr/local/etc/php/conf.d/zz-osticket.ini

# Bake osTicket into the image (dev overrides this with a bind mount, see docker-compose.dev.yml)
COPY --chown=www-data:www-data osTicket/upload/ /var/www/html/
# The fork's Greek language pack (texts of the React screens included). It goes last so it also replaces an older
# el.phar that migrate-to-docker.sh copied from the old site into the git-ignored include/i18n folder.
COPY --chown=www-data:www-data languages/el.phar /var/www/html/include/i18n/el.phar
COPY --from=frontend --chown=www-data:www-data /src/osTicket/upload/scp/app/ /var/www/html/scp/app/

# The bundled images, to refresh the volume mounted over images/ (see docker-entrypoint.sh)
RUN cp -a /var/www/html/images /opt/osticket-images

# The installer is kept out of the web root; docker-entrypoint.sh copies it in only to install
RUN mv /var/www/html/setup /opt/osticket-setup && mkdir /var/www/html/setup

# Keep ost-config.php on a volume so the install survives container recreation
RUN mkdir -p /var/osticket-config \
    && chown www-data:www-data /var/osticket-config \
    && ln -sf /var/osticket-config/ost-config.php /var/www/html/include/ost-config.php

RUN chmod 775 /var/www/html

ENTRYPOINT ["docker-entrypoint.sh"]