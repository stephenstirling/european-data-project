#!/bin/sh
# ---------------------------------------------------------------------------
# Postgres backup loop for European Data Project.
#
# WHY THIS MATTERS MORE THAN IT LOOKS: most series here are re-fetchable —
# Eurostat and HRMMU will hand you the same history again. The GDELT
# news-volume series is NOT. The DOC API only serves a limited recent window,
# so every day the fetcher runs you accumulate history that cannot be
# reconstructed from any source. Lose the volume and that record is simply
# gone. The fetch_log is likewise unrecoverable.
#
# Writes compressed pg_dump files to /backups (mount this to a NAS share, NOT
# to a Docker volume — a volume lost with the stack takes the backups too).
#
# Retention:
#   - daily dumps kept for KEEP_DAYS (default 30)
#   - the dump taken on the 1st of each month is kept indefinitely, so you
#     retain a long tail without unbounded growth
# ---------------------------------------------------------------------------
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
KEEP_DAYS="${KEEP_DAYS:-30}"
INTERVAL="${BACKUP_INTERVAL_SECONDS:-86400}"

log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') [backup] $*"; }

mkdir -p "$BACKUP_DIR/daily" "$BACKUP_DIR/monthly"

run_backup() {
  stamp=$(date -u '+%Y%m%d-%H%M%S')
  day_of_month=$(date -u '+%d')
  target="$BACKUP_DIR/daily/edp-$stamp.sql.gz"
  raw="$BACKUP_DIR/daily/.edp-$stamp.sql.raw"
  tmp="$target.partial"

  log "dumping to $target"

  # Dump UNCOMPRESSED to a temp file first, deliberately not piped into gzip.
  #
  # A `pg_dump | gzip > file` pipeline reports gzip's exit status, not
  # pg_dump's — and gzip succeeds happily on empty input. That combination
  # turns a failed dump into a 0-byte file recorded as a success, which is the
  # precise failure mode backups exist to prevent. Separating the steps means
  # pg_dump's own exit code is the one we act on.
  if ! PGPASSWORD="$POSTGRES_PASSWORD" pg_dump \
        -h "${POSTGRES_HOST:-db}" \
        -U "$POSTGRES_USER" \
        -d "$POSTGRES_DB" \
        --no-owner --no-privileges > "$raw"; then
    log "FAILED — pg_dump exited non-zero, nothing kept"
    rm -f "$raw"
    return 1
  fi

  # Second guard: a dump can exit 0 and still be useless (empty database,
  # truncated write, disk full mid-stream). Require both a plausible size and
  # the table definitions we expect to be there.
  raw_size=$(wc -c < "$raw")
  if [ "$raw_size" -lt 512 ]; then
    log "FAILED — dump is only ${raw_size} bytes, refusing to keep it"
    rm -f "$raw"
    return 1
  fi
  if ! grep -q 'CREATE TABLE' "$raw"; then
    log "FAILED — dump contains no CREATE TABLE statements, refusing to keep it"
    rm -f "$raw"
    return 1
  fi

  if ! gzip -9 -c "$raw" > "$tmp"; then
    log "FAILED — compression failed, nothing kept"
    rm -f "$raw" "$tmp"
    return 1
  fi
  rm -f "$raw"

  # Verify the archive actually decompresses before we accept it as a backup.
  if ! gzip -t "$tmp"; then
    log "FAILED — archive failed integrity check, nothing kept"
    rm -f "$tmp"
    return 1
  fi

  mv "$tmp" "$target"
  size=$(du -h "$target" | cut -f1)
  log "ok — $size (uncompressed ${raw_size} bytes)"

  # First of the month: keep a copy that pruning never touches.
  if [ "$day_of_month" = "01" ]; then
    cp "$target" "$BACKUP_DIR/monthly/edp-$(date -u '+%Y%m').sql.gz"
    log "archived monthly copy"
  fi

  # Prune old dailies. Monthlies are deliberately excluded.
  deleted=$(find "$BACKUP_DIR/daily" -name 'edp-*.sql.gz' -type f \
              -mtime "+$KEEP_DAYS" -print -delete | wc -l)
  [ "$deleted" -gt 0 ] && log "pruned $deleted dump(s) older than $KEEP_DAYS days"

  # Leave a restore hint next to the files, for whoever needs it at 2am.
  cat > "$BACKUP_DIR/RESTORE.md" <<'EOF'
# Restoring a backup

1. Stop the stack so nothing writes while you restore:
       docker compose down

2. Bring up only the database:
       docker compose up -d db

3. Restore the dump you want (this replaces current contents):
       gunzip -c /path/to/edp-YYYYMMDD-HHMMSS.sql.gz \
         | docker compose exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"

4. Start everything else:
       docker compose up -d

To inspect a dump without restoring it:
       gunzip -c edp-*.sql.gz | head -50

Note: monthly/ holds one permanent copy per month and is never pruned.
daily/ rotates. Verify a restore occasionally — an untested backup is a
guess, not a backup.
EOF
  return 0
}

log "starting; interval ${INTERVAL}s, keeping ${KEEP_DAYS} days of dailies"
while true; do
  run_backup || log "continuing despite failure; will retry next cycle"
  sleep "$INTERVAL"
done
