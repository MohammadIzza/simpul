#!/usr/bin/env bash
# Auto-deploy SIMPUL: tarik origin/main bila ada commit baru yang CI-nya lulus,
# lalu bangun ulang kontainer runtime (db, api, web). Tidak pernah menjalankan ETL,
# tidak menyentuh basis data, dan tidak memicu login MAGMA secara manual.
set -euo pipefail

REPO_DIR="${REPO_DIR:-$HOME/simpul}"
REPO_GH="${REPO_GH:-MohammadIzza/simpul}"
CABANG="${CABANG:-main}"
JOB_CI="${JOB_CI:-tes}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8080/api/health}"
STATE_DIR="${STATE_DIR:-$HOME/.local/state/simpul-deploy}"
export PATH="$HOME/.local/bin:$PATH"

log() { echo "[simpul-deploy] $*"; }
mkdir -p "$STATE_DIR"
exec 9>"$STATE_DIR/lock"
flock -n 9 || { log "deploy lain sedang berjalan"; exit 0; }

cd "$REPO_DIR"
git fetch --quiet origin "$CABANG"
LAMA=$(git rev-parse HEAD)
BARU=$(git rev-parse "origin/$CABANG")
[ "$LAMA" = "$BARU" ] && exit 0

if [ "$(cat "$STATE_DIR/ditolak" 2>/dev/null)" = "$BARU" ]; then exit 0; fi

if ! git diff --quiet || ! git diff --cached --quiet; then
  log "ada perubahan lokal yang belum di-commit; deploy dibatalkan"; exit 1
fi
if ! git merge-base --is-ancestor "$LAMA" "$BARU"; then
  log "origin/$CABANG bukan lanjutan HEAD (history ditulis ulang?); tangani manual"; exit 1
fi

CI=$(gh api "repos/$REPO_GH/commits/$BARU/check-runs" --jq \
  "[.check_runs[] | select(.name==\"$JOB_CI\")] | if length==0 then \"belum\" else (.[0] | if .status!=\"completed\" then \"jalan\" else .conclusion end) end")
case "$CI" in
  success) ;;
  belum|jalan) log "CI untuk ${BARU:0:7} $CI; dicoba lagi nanti"; exit 0 ;;
  *) log "CI untuk ${BARU:0:7} = $CI; commit ini tidak di-deploy"; echo "$BARU" > "$STATE_DIR/ditolak"; exit 0 ;;
esac

BERUBAH=$(git diff --name-only "$LAMA" "$BARU")
log "deploy ${LAMA:0:7} -> ${BARU:0:7}"
echo "$BERUBAH" | sed 's/^/  /'

terapkan() {
  docker compose up -d --build db api web
  # Mount berkas tunggal di web memegang inode lama setelah git mengganti berkas.
  docker compose restart web >/dev/null
}

sehat() {
  for _ in $(seq 1 60); do
    if curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null | grep -q '"termuat":true'; then return 0; fi
    sleep 5
  done
  return 1
}

git merge --ff-only --quiet "$BARU"
terapkan
if sehat; then
  log "selesai: ${BARU:0:7} berjalan dan sehat"
  docker image prune -f >/dev/null || true
  exit 0
fi

log "health gagal setelah deploy ${BARU:0:7}; kembali ke ${LAMA:0:7}"
git reset --hard --quiet "$LAMA"
echo "$BARU" > "$STATE_DIR/ditolak"
terapkan
if sehat; then log "rollback ke ${LAMA:0:7} berhasil"; else log "rollback juga belum sehat; periksa manual"; fi
exit 1
