# HTTPS between the reverse proxy and this container. Mounted by docker-compose.tls.yml.
listen 8443 ssl;
ssl_certificate /etc/nginx/certs/server.crt;
ssl_certificate_key /etc/nginx/certs/server.key;
ssl_protocols TLSv1.3;
ssl_session_tickets off;
