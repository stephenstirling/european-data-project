#!/bin/sh
# ---------------------------------------------------------------------------
# Compute CSP hashes for the inline <script> blocks in a rendered index.html,
# so script-src can drop 'unsafe-inline'.
#
# WHY AT RUNTIME rather than baked into the image:
#   - one inline script carries the GA measurement ID, substituted at startup,
#     so its text differs per deployment;
#   - index.html is bind-mounted for live editing, so a precomputed hash goes
#     stale the moment it is edited — silently, because the browser just
#     refuses to run the script.
# Hashing the file actually being served removes both failure modes.
#
# Only <script> blocks WITHOUT a src attribute are hashed. External scripts are
# covered by the host allowlist instead. JSON-LD is included: the browser still
# treats it as a script element for CSP purposes.
#
# Prints a space-separated list of 'sha256-...' tokens.
# ---------------------------------------------------------------------------
set -eu
FILE="${1:?usage: csp-hashes.sh <rendered index.html>}"
DIR=$(mktemp -d)
trap 'rm -rf "$DIR"' EXIT

# Split each inline block into its own file.
#
# The hash must cover EXACTLY the bytes the browser sees as the element's text
# content: everything between the ">" of the opening tag and the "<" of the
# closing one. With the tags on their own lines that includes a LEADING
# newline and a TRAILING newline. Dropping either produces a hash that looks
# plausible and fails silently in the browser — which is what happened on the
# first attempt here.
awk -v dir="$DIR" '
  /<script[^>]*src=/ { next }                 # external: covered by host allowlist
  /<script[^>]*>/    { n++; f = dir "/" n; next }
  /<\/script>/       { if (f) { printf "\n" > f; close(f); f = "" } next }
  { if (f) printf "\n%s", $0 > f }
' "$FILE"

OUT=""
for f in "$DIR"/*; do
  [ -f "$f" ] || continue
  H=$(openssl dgst -sha256 -binary < "$f" | openssl base64 -A)
  OUT="$OUT 'sha256-$H'"
done
echo "$OUT" | sed 's/^ *//'
