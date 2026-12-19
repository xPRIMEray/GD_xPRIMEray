#!/usr/bin/env bash
# REACH-R1B diagnostic rung driver. This produces diagnostic evidence, not a
# Formal scientific publication. One Godot process is used per requested rung.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
W="${XPRIME_WORKTREE:-$(cd "$SCRIPT_DIR/../.." && pwd -P)}"
G="${XPRIME_GODOT:-${GODOT4_MONO:-}}"
if [[ -n "${XPRIME_PYTHON:-}" ]]; then PYTHON="$XPRIME_PYTHON"
elif command -v python.exe >/dev/null 2>&1; then PYTHON=python.exe
else PYTHON=python3
fi
ROOT="${1:?usage: run_pilot.sh <output-relative-to-worktree> <run-id> [rungs]}"
RID="${2:?missing run-id}"
RUNG_CSV="${3:-reference,extended}"

[[ -n "$G" && -x "$G" ]] || { echo "STOP: set XPRIME_GODOT to the Godot 4.5.1 Mono console executable"; exit 3; }
[[ "$ROOT" != /* && "$ROOT" != *..* ]] || { echo "STOP: output path must be relative and traversal-free"; exit 2; }

native_path() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"
  elif command -v wslpath >/dev/null 2>&1; then wslpath -w "$1"
  else printf '%s\n' "$1"
  fi
}
if command -v git.exe >/dev/null 2>&1; then
  GIT=(git.exe -C "$(native_path "$W")" --no-optional-locks)
else
  GIT=(git -C "$W" --no-optional-locks)
fi

OUT="$W/$ROOT/$RID"
[[ ! -e "$OUT" ]] || { echo "STOP: $OUT exists"; exit 2; }

DLL="$W/.godot/mono/temp/bin/Debug/Physical Light and Camera Units.dll"
[[ -f "$W/.godot/mono/temp/bin/Debug/GodotSharp.dll" && -f "$DLL" ]] || {
  echo "STOP: qualified game build is unavailable"; exit 3;
}

# Measure source state before creating output. Never accept a caller's claim of
# cleanliness. The digest covers status plus tracked diff and is diagnostic
# provenance; it does not promote a dirty run to scientific authority.
COMMIT="$("${GIT[@]}" rev-parse HEAD)"
STATUS="$("${GIT[@]}" status --porcelain=v1 -uall)"
SOURCE_STATE=clean
[[ -z "$STATUS" ]] || SOURCE_STATE=dirty
UNTRACKED_HASHES="$(while IFS= read -r -d '' rel; do
  printf '%s  %s\n' "$(sha256sum "$W/$rel" | cut -c1-64)" "$rel"
done < <("${GIT[@]}" ls-files --others --exclude-standard -z) | sort)"
SOURCE_FINGERPRINT="$({
  printf '%s\n' "$COMMIT" "$STATUS" "$UNTRACKED_HASHES"
  "${GIT[@]}" diff --binary HEAD --
} | sha256sum | cut -c1-64)"
DLL_SHA="$(sha256sum "$DLL" | cut -c1-64)"

if tasklist //FI "IMAGENAME eq Godot_v4.5.1-stable_mono_win64_console.exe" 2>/dev/null | grep -qi godot; then
  echo "STOP: another Godot process is running"; exit 6
fi

mkdir -p "$OUT"
printf '%s\n' "$DLL_SHA" > "$OUT/dll_sha256.txt"
printf '%s\n' "$COMMIT" > "$OUT/commit.txt"
printf '%s\n' "$SOURCE_STATE" > "$OUT/source_state.txt"
printf '%s\n' "$SOURCE_FINGERPRINT" > "$OUT/source_fingerprint_sha256.txt"
printf '%s\n' "$STATUS" > "$OUT/source_status_porcelain.txt"
printf '%s\n' "$UNTRACKED_HASHES" > "$OUT/untracked_sha256.txt"
printf '' > "$OUT/.gdignore"

policy_args() {
  case "$1" in
    reference) echo "--steps=350 --step-length=0.05 --min-step=0.05 --max-step=0.2" ;;
    intermediate) echo "--steps=525 --step-length=0.05 --min-step=0.05 --max-step=0.2" ;;
    extended) echo "--steps=700 --step-length=0.05 --min-step=0.05 --max-step=0.2" ;;
    smoke) echo "--steps=2 --step-length=0.05 --min-step=0.05 --max-step=0.2 --smoke-film-scale=0.05 --budget-frames=1000" ;;
    *) echo "STOP: unsupported rung $1" >&2; return 2 ;;
  esac
}

IFS=',' read -r -a RUNGS <<< "$RUNG_CSV"
for P in "${RUNGS[@]}"; do
  A="$(policy_args "$P")"
  FINAL="$OUT/$P"
  STAGE="$OUT/.${P}.staging"
  [[ ! -e "$FINAL" && ! -e "$STAGE" ]] || { echo "STOP: rung destination collision: $P"; exit 2; }
  mkdir "$STAGE"

  set +e
  ( cd "$STAGE" && APPDATA="$(native_path "$STAGE/appdata")" timeout 5400 "$G" --headless \
      --path "$(native_path "$W")" \
      --script res://experiments/reach_r1b/reach_capture.gd -- \
      "--out=$(native_path "$STAGE/cap")" "--label=$P" $A \
      --live=off --render-step-max-ms=600000 --recorder=true \
      "--commit=$COMMIT" "--source-state=$SOURCE_STATE" "--diff-sha=$SOURCE_FINGERPRINT" \
      > run.out 2> run.err )
  RC=$?
  set -e
  if [[ $RC -ne 0 ]]; then
    printf '%s\n' "$RC" > "$STAGE/FAILED_EXIT_CODE.txt"
    echo "STOP: $P capture failed rc=$RC; retained $STAGE"; exit "$RC"
  fi

  for required in cap/meta.json cap/film.png cap/film_hit_target.bin cap/film_hit_position_f32x3.bin; do
    [[ -s "$STAGE/$required" ]] || { echo "STOP: $P missing $required; retained $STAGE"; exit 7; }
  done
  "$PYTHON" -I "$(native_path "$SCRIPT_DIR/verify_capture.py")" "$(native_path "$STAGE/cap")" \
    --expected-commit "$COMMIT" --expected-label "$P" \
    --expected-source-fingerprint "$SOURCE_FINGERPRINT"
  printf '{"authority":"diagnostic-only","label":"%s","commit":"%s","source_state":"%s","source_fingerprint_sha256":"%s"}\n' \
    "$P" "$COMMIT" "$SOURCE_STATE" "$SOURCE_FINGERPRINT" > "$STAGE/COMPLETE.json"
  ( cd "$STAGE" && find . -type f ! -name SHA256SUMS.txt -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS.txt )
  mv "$STAGE" "$FINAL"
done

( cd "$OUT" && find . -type f ! -name SHA256SUMS.txt -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS.txt )
echo "REACH_R1B_DIAGNOSTIC PASS run=$RID rungs=$RUNG_CSV source_state=$SOURCE_STATE fingerprint=$SOURCE_FINGERPRINT"
