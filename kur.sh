#!/usr/bin/env bash
# kur.sh: skill ve hook'ları ~/.claude altına kurar; tekrar koşulabilir.
# Ayrıntı ve seçenekler: ./kur.sh --help
set -u
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! command -v python3 >/dev/null 2>&1; then
  echo "kur: python3 gerekli (3.9+)" >&2
  exit 2
fi
exec python3 "$here/kurulum/kur.py" "$@"
