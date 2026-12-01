#!/bin/sh
set -e

CERT_FILE="${SSL_CERT_FILE:-/app/certs/server.crt}"
KEY_FILE="${SSL_KEY_FILE:-/app/certs/server.key}"

if [ ! -f "$KEY_FILE" ] || [ ! -f "$CERT_FILE" ]; then
    echo "[DOCKER] Certificat ou cle TLS absent ($CERT_FILE / $KEY_FILE) : bascule automatique en --no-tls."
    ARGS=""
    for arg in "$@"; do
        if [ "$arg" = "--tls" ]; then
            ARGS="$ARGS --no-tls"
        else
            ARGS="$ARGS $arg"
        fi
    done
    # Si ni --tls ni --no-tls n'était dans la commande, forcer --no-tls
    case " $* " in
        *" --tls "*|*" --no-tls "*) exec $ARGS ;;
        *) exec "$@" --no-tls ;;
    esac
fi

exec "$@"
