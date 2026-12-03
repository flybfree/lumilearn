#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf '%s\n' 'Usage: bash install.sh [--lan-address PRIVATE_IPV4] [--skip-admin]'
}

lan_address=
skip_admin=false
while (($#)); do
    case "$1" in
        --lan-address)
            if (($# < 2)); then usage >&2; exit 2; fi
            lan_address=$2
            if [[ -z "$lan_address" ]]; then usage >&2; exit 2; fi
            shift 2
            ;;
        --skip-admin) skip_admin=true; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if ! command -v docker >/dev/null || ! docker compose version >/dev/null; then
    printf '%s\n' 'Install Docker Engine and the Docker Compose plugin before running this installer.' >&2
    exit 1
fi
if [[ "$(docker info --format '{{.OSType}}')" != linux ]]; then
    printf '%s\n' 'Start Docker and make sure the current user can run Linux containers.' >&2
    exit 1
fi

if [[ -n "$lan_address" ]]; then
    if [[ ! "$lan_address" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] ||
       ! awk -F. '
            { for (i=1; i<=4; i++) if ($i > 255 || ($i ~ /^0/ && length($i)>1)) exit 1 }
            $1 == 10 || ($1 == 172 && $2 >= 16 && $2 <= 31) || ($1 == 192 && $2 == 168) { exit 0 }
            { exit 1 }
        ' <<< "$lan_address"; then
        printf '%s\n' 'Enter a private IPv4 address assigned to this Docker host.' >&2
        exit 2
    fi
fi

if [[ ! -e .env ]]; then
    bind_ip=${lan_address:-127.0.0.1}
    site_address=${lan_address:-localhost}
    db_password=$(od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]')
    secret_key=$(od -An -N48 -tx1 /dev/urandom | tr -d '[:space:]')
    (
        umask 077
        set -C
        cat > .env <<EOF
SITE_ADDRESS=$site_address
PUBLIC_BASE_URL=https://$site_address
DJANGO_ALLOWED_HOSTS=$site_address
LUMILEARN_BIND_IP=$bind_ip
LUMILEARN_CADDY_TLS="tls internal"
DJANGO_SECRET_KEY=$secret_key
POSTGRES_DB=lumilearn
POSTGRES_USER=lumilearn
POSTGRES_PASSWORD=$db_password
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
EOF
    )
    printf '%s\n' 'Created .env for this installation.'
else
    printf '%s\n' 'Using the existing .env and its network settings.'
fi

export LUMILEARN_ENV_FILE=.env
compose=(docker compose --env-file .env)
"${compose[@]}" up -d --build --wait --wait-timeout 180
status=0
"${compose[@]}" exec -T web python manage.py shell --no-imports -c \
    'from apps.accounts.models import User; raise SystemExit(0 if User.objects.filter(is_superuser=True, is_active=True).exists() else 3)' || status=$?
case "$status" in
    0) printf '%s\n' 'An active administrator is already configured.' ;;
    3)
        if [[ "$skip_admin" == true || ! -t 0 || ! -t 1 ]]; then
            printf '%s\n' 'Create the administrator with: docker compose exec web python manage.py createsuperuser'
        else
            "${compose[@]}" exec web python manage.py createsuperuser
        fi
        ;;
    *) exit "$status" ;;
esac

if "${compose[@]}" exec -T caddy test -f /data/caddy/pki/authorities/local/root.crt; then
    mkdir -p .lumilearn
    "${compose[@]}" cp caddy:/data/caddy/pki/authorities/local/root.crt .lumilearn/caddy-root.crt
    printf '%s\n' 'Trust the public certificate at .lumilearn/caddy-root.crt on devices that use this site.'
fi
site=$("${compose[@]}" exec -T web printenv PUBLIC_BASE_URL)
printf '\nLumiLearn is running at %s\n' "$site"
printf '%s\n' 'Invitation links are available under course Enrolments. Configure SMTP if you want automatic email delivery.'
