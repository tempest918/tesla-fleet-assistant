#!/usr/bin/env bash
# Generate the prime256v1 key pair required by Tesla Fleet API virtual keys.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PRIVATE_KEY_PATH="${TESLA_PRIVATE_KEY_PATH:-${ROOT_DIR}/secrets/private-key.pem}"
PUBLIC_KEY_PATH="${TESLA_PUBLIC_KEY_PATH:-${ROOT_DIR}/public/.well-known/appspecific/com.tesla.3p.public-key.pem}"
FORCE=0

usage() {
  cat <<'EOF'
Usage: scripts/generate_keys.sh [--force]

Generates a prime256v1 elliptic-curve key pair with OpenSSL.
  Private key: $TESLA_PRIVATE_KEY_PATH (default: ./secrets/private-key.pem), mode 0600
  Public key:  ./public/.well-known/appspecific/com.tesla.3p.public-key.pem

The private key is never written under public/. Re-run with --force to overwrite.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --force) FORCE=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if ! command -v openssl >/dev/null 2>&1; then
  echo "openssl is required to generate the Tesla key pair." >&2
  exit 1
fi

if [[ -f "${PRIVATE_KEY_PATH}" && "${FORCE}" -ne 1 ]]; then
  echo "Private key already exists at ${PRIVATE_KEY_PATH}. Re-run with --force to overwrite." >&2
  exit 1
fi

mkdir -p "$(dirname "${PRIVATE_KEY_PATH}")"
mkdir -p "$(dirname "${PUBLIC_KEY_PATH}")"
chmod 700 "$(dirname "${PRIVATE_KEY_PATH}")" || true

umask 077
openssl ecparam -name prime256v1 -genkey -noout -out "${PRIVATE_KEY_PATH}"
chmod 600 "${PRIVATE_KEY_PATH}"
openssl ec -in "${PRIVATE_KEY_PATH}" -pubout -out "${PUBLIC_KEY_PATH}"
chmod 644 "${PUBLIC_KEY_PATH}"

echo "Wrote private key to ${PRIVATE_KEY_PATH} (mode 0600)."
echo "Wrote public key to ${PUBLIC_KEY_PATH}."
echo "Host the public key at https://<TESLA_DOMAIN>/.well-known/appspecific/com.tesla.3p.public-key.pem"
