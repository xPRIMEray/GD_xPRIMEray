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
usage() {
  echo "usage: run_pilot.sh <W:-campaign-root> <run-id> [rungs]"
  echo "       run_pilot.sh <W:-campaign-root> --prereg <file> --prereg-sha256 <sha> --run-id <id>"
  echo "       run_pilot.sh --print-identity"
  exit 2
}
PREREG=""; PREREG_SHA=""; RID=""; RUNG_CSV=""; CAMPAIGN_ROOT=""; PRINT_IDENTITY=0
if [[ "${1:-}" == --print-identity ]]; then
  [[ $# -eq 1 ]] || usage
  PRINT_IDENTITY=1
elif [[ "${2:-}" == --prereg ]]; then
  # The preregistration is the only source of settings: no rung list and no other argument is accepted.
  [[ $# -eq 7 && "$4" == --prereg-sha256 && "$6" == --run-id ]] || usage
  CAMPAIGN_ROOT="$1"; PREREG="$3"; PREREG_SHA="$5"; RID="$7"
else
  [[ $# -ge 2 && $# -le 3 && "$1" != --* && "$2" != --* ]] || usage
  CAMPAIGN_ROOT="$1"; RID="$2"; RUNG_CSV="${3:-reference,extended}"
fi

[[ -n "$G" && -x "$G" ]] || { echo "STOP: set XPRIME_GODOT to the Godot 4.5.1 Mono console executable"; exit 3; }
native_path() {
  if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"
  elif command -v wslpath >/dev/null 2>&1; then wslpath -w "$1"
  else printf '%s\n' "$1"
  fi
}
if command -v git.exe >/dev/null 2>&1; then
  GIT=(git.exe -c core.autocrlf=false -c core.eol=lf -C "$(native_path "$W")" --no-optional-locks)
else
  GIT=(git -c core.autocrlf=false -c core.eol=lf -C "$W" --no-optional-locks)
fi

DLL="$W/.godot/mono/temp/bin/Debug/Physical Light and Camera Units.dll"
[[ -f "$W/.godot/mono/temp/bin/Debug/GodotSharp.dll" && -f "$DLL" ]] || {
  echo "STOP: qualified game build is unavailable"; exit 3;
}

SOURCE_FINGERPRINT_ALGORITHM=reach-r1b-source-state-v2
AUTHORED_DIFF_ALGORITHM=reach-r1b-authored-diff-v1
SOURCE_PATHS=(-- .)

# Exact v2 serialization: algorithm id, commit, porcelain status, sorted
# untracked path+byte hashes and Git binary diff, each section NUL-delimited.
# Nothing is excluded: campaign output lives outside every worktree. UID sidecars
# remain source state and therefore make the tree dirty, per repository policy.
measure_source() {
  COMMIT="$("${GIT[@]}" rev-parse HEAD)"
  STATUS="$("${GIT[@]}" status --porcelain=v1 -uall "${SOURCE_PATHS[@]}")"
  SOURCE_STATE=clean
  [[ -z "$STATUS" ]] || SOURCE_STATE=dirty
  UNTRACKED_HASHES="$(while IFS= read -r -d '' rel; do
    printf '%s  %s\n' "$(sha256sum "$W/$rel" | cut -c1-64)" "$rel"
  done < <("${GIT[@]}" ls-files --others --exclude-standard -z "${SOURCE_PATHS[@]}") | sort)"
  SOURCE_FINGERPRINT="$({
    printf '%s\0%s\0%s\0%s\0' "$SOURCE_FINGERPRINT_ALGORITHM" "$COMMIT" "$STATUS" "$UNTRACKED_HASHES"
    "${GIT[@]}" diff --binary HEAD "${SOURCE_PATHS[@]}"
  } | sha256sum | cut -c1-64)"
  AUTHORED_DIFF_SHA=""
  if [[ "$SOURCE_STATE" != clean ]]; then
    AUTHORED_DIFF_SHA="$({
      printf '%s\0%s\0%s\0' "$AUTHORED_DIFF_ALGORITHM" "$STATUS" "$UNTRACKED_HASHES"
      "${GIT[@]}" diff --binary HEAD "${SOURCE_PATHS[@]}"
    } | sha256sum | cut -c1-64)"
  fi
}

measure_source
INITIAL_COMMIT="$COMMIT"
INITIAL_SOURCE_STATE="$SOURCE_STATE"
INITIAL_SOURCE_FINGERPRINT="$SOURCE_FINGERPRINT"
INITIAL_AUTHORED_DIFF_SHA="$AUTHORED_DIFF_SHA"
DLL_SHA="$(sha256sum "$DLL" | cut -c1-64)"

if [[ -n "${XPRIME_EXPECTED_DLL_SHA256:-}" ]]; then
  [[ "$XPRIME_EXPECTED_DLL_SHA256" =~ ^[0-9a-f]{64}$ && "$DLL_SHA" == "$XPRIME_EXPECTED_DLL_SHA256" ]] || {
    echo "STOP: DLL does not match XPRIME_EXPECTED_DLL_SHA256"; exit 4;
  }
  DLL_VALIDATION=expected_sha256
else
  while IFS= read -r -d '' rel; do
    [[ ! "$W/$rel" -nt "$DLL" ]] || { echo "STOP: stale DLL; tracked build input is newer: $rel"; exit 4; }
  done < <("${GIT[@]}" ls-files -z -- '*.cs' '*.csproj' '*.props' '*.targets' 'global.json' 'NuGet.config' 'Directory.*' 'packages.lock.json')
  DLL_VALIDATION=tracked_inputs_not_newer
fi

if [[ $PRINT_IDENTITY -eq 1 ]]; then
  printf 'commit=%s\nsource_state=%s\nsource_fingerprint_sha256=%s\ndll_sha256=%s\n' \
    "$COMMIT" "$SOURCE_STATE" "$SOURCE_FINGERPRINT" "$DLL_SHA"
  exit 0
fi

campaign() { "$PYTHON" -I "$(native_path "$SCRIPT_DIR/campaign.py")" "$@"; }
PREREG_ARGS=()
[[ -z "$PREREG" ]] || PREREG_ARGS=(--prereg "$(native_path "$PREREG")" --prereg-sha256 "$PREREG_SHA")
ROOT_NATIVE="$(campaign open --root "$CAMPAIGN_ROOT" --worktree "$(native_path "$W")" "${PREREG_ARGS[@]}" | tr -d '\r')"

CELL=""; REPLICATE=""; CELL_ARGS=""; WALL=5400
if [[ -n "$PREREG" ]]; then
  PLAN="$(campaign plan --root "$ROOT_NATIVE" --run-id "$RID" "${PREREG_ARGS[@]}" | tr -d '\r')"
  field() { printf '%s\n' "$PLAN" | sed -n "s/^$1=//p"; }
  CELL="$(field CELL)"; REPLICATE="$(field REPLICATE)"; WALL="$(field WALL)"; CELL_ARGS="$(field ARGS)"
  [[ "$(field COMMIT)" == "$COMMIT" ]] || { echo "STOP: commit differs from preregistration"; exit 4; }
  [[ "$(field FINGERPRINT)" == "$SOURCE_FINGERPRINT" ]] || { echo "STOP: source fingerprint differs from preregistration"; exit 4; }
  [[ "$(field DLL)" == "$DLL_SHA" ]] || { echo "STOP: DLL differs from preregistration"; exit 4; }
  RUNG_CSV="$CELL"
else
  IFS=',' read -r -a RUNGS <<< "$RUNG_CSV"
  declare -A SEEN=()
  LAST_RANK=-1
  for P in "${RUNGS[@]}"; do
    [[ -z "${SEEN[$P]:-}" ]] || { echo "STOP: duplicate rung $P"; exit 2; }
    SEEN[$P]=1
    case "$P" in smoke) RANK=0;; reference) RANK=350;; intermediate) RANK=525;; extended) RANK=700;; *) echo "STOP: unsupported rung $P"; exit 2;; esac
    [[ ${#RUNGS[@]} -eq 1 || "$P" != smoke ]] || { echo "STOP: smoke cannot be mixed with measurement rungs"; exit 2; }
    [[ $RANK -gt $LAST_RANK ]] || { echo "STOP: rungs must be strictly ordered by step budget"; exit 2; }
    LAST_RANK=$RANK
  done
fi

if powershell.exe -NoProfile -Command \
    '$p = Get-CimInstance Win32_Process | Where-Object { $_.Name -like "Godot*" -and $_.CommandLine -notmatch "--editor" }; if ($p) { exit 0 } else { exit 1 }' \
    >/dev/null 2>&1; then
  echo "STOP: another Godot process is running"; exit 6
fi

campaign claim --root "$ROOT_NATIVE" --worktree "$(native_path "$W")" --run-id "$RID" "${PREREG_ARGS[@]}"
if command -v cygpath >/dev/null 2>&1; then OUT="$(cygpath -u "$ROOT_NATIVE")/$RID"
else OUT="$(wslpath -u "$ROOT_NATIVE")/$RID"
fi
printf '%s\n' "$DLL_SHA" > "$OUT/dll_sha256.txt"
printf '%s\n' "$COMMIT" > "$OUT/commit.txt"
printf '%s\n' "$SOURCE_STATE" > "$OUT/source_state.txt"
printf '%s\n' "$SOURCE_FINGERPRINT" > "$OUT/source_fingerprint_sha256.txt"
printf '%s\n' "$SOURCE_FINGERPRINT_ALGORITHM" > "$OUT/source_fingerprint_algorithm.txt"
printf '%s\n' "$AUTHORED_DIFF_SHA" > "$OUT/authored_diff_sha256.txt"
printf '%s\n' "$AUTHORED_DIFF_ALGORITHM" > "$OUT/authored_diff_algorithm.txt"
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
  measure_source
  [[ "$COMMIT" == "$INITIAL_COMMIT" && "$SOURCE_STATE" == "$INITIAL_SOURCE_STATE" &&
     "$SOURCE_FINGERPRINT" == "$INITIAL_SOURCE_FINGERPRINT" && "$AUTHORED_DIFF_SHA" == "$INITIAL_AUTHORED_DIFF_SHA" ]] || {
    echo "STOP: source state changed before rung $P"; exit 8;
  }
  [[ "$(sha256sum "$DLL" | cut -c1-64)" == "$DLL_SHA" ]] || { echo "STOP: DLL changed before rung $P"; exit 8; }
  if [[ -n "$PREREG" ]]; then A="$CELL_ARGS"; else A="$(policy_args "$P")"; fi
  FINAL="$OUT/$P"
  STAGE="$OUT/.${P}.staging"
  [[ ! -e "$FINAL" && ! -e "$STAGE" ]] || { echo "STOP: rung destination collision: $P"; exit 2; }
  mkdir "$STAGE"

  set +e
  ( cd "$STAGE" && APPDATA="$(native_path "$STAGE/appdata")" timeout "$WALL" "$G" --headless \
      --path "$(native_path "$W")" \
      --script res://experiments/reach_r1b/reach_capture.gd -- \
      "--out=$(native_path "$STAGE/cap")" "--label=$P" $A \
      "--campaign-root=$ROOT_NATIVE" "--run-id=$RID" \
      "--prereg-sha=$PREREG_SHA" "--cell-id=$CELL" "--replicate-id=$REPLICATE" \
      --live=off --render-step-max-ms=600000 --recorder=true \
      "--commit=$COMMIT" "--source-state=$SOURCE_STATE" "--diff-sha=$AUTHORED_DIFF_SHA" \
      "--source-fingerprint=$SOURCE_FINGERPRINT" "--source-fingerprint-algorithm=$SOURCE_FINGERPRINT_ALGORITHM" \
      "--authored-diff-algorithm=$AUTHORED_DIFF_ALGORITHM" \
      "--dll-sha=$DLL_SHA" "--dll-validation=$DLL_VALIDATION" \
      > run.out 2> run.err )
  RC=$?
  set -e
  if [[ $RC -ne 0 ]]; then
    printf '%s\n' "$RC" > "$STAGE/FAILED_EXIT_CODE.txt"
    echo "STOP: $P capture failed rc=$RC; retained $STAGE"; exit "$RC"
  fi

  measure_source
  [[ "$COMMIT" == "$INITIAL_COMMIT" && "$SOURCE_STATE" == "$INITIAL_SOURCE_STATE" &&
     "$SOURCE_FINGERPRINT" == "$INITIAL_SOURCE_FINGERPRINT" && "$AUTHORED_DIFF_SHA" == "$INITIAL_AUTHORED_DIFF_SHA" ]] || {
    echo "STOP: source state changed during rung $P; retained $STAGE"; exit 8;
  }
  [[ "$(sha256sum "$DLL" | cut -c1-64)" == "$DLL_SHA" ]] || { echo "STOP: DLL changed during rung $P; retained $STAGE"; exit 8; }

  for required in cap/meta.json cap/film.png cap/film_hit_target.bin cap/film_hit_position_f32x3.bin; do
    [[ -s "$STAGE/$required" ]] || { echo "STOP: $P missing $required; retained $STAGE"; exit 7; }
  done
  "$PYTHON" -I "$(native_path "$SCRIPT_DIR/verify_capture.py")" "$(native_path "$STAGE/cap")" \
    --expected-commit "$COMMIT" --expected-label "$P" \
    --expected-source-fingerprint "$SOURCE_FINGERPRINT" --expected-dll-sha256 "$DLL_SHA" \
    --expected-source-state "$SOURCE_STATE"
  if [[ -n "$PREREG" ]]; then
    campaign check --run-id "$RID" --rung "$(native_path "$STAGE")" "${PREREG_ARGS[@]}" || {
      echo "STOP: $P violates the preregistration; retained $STAGE"; exit 9; }
  fi
  printf '{"authority":"diagnostic-only","label":"%s","commit":"%s","source_state":"%s","source_fingerprint_sha256":"%s","source_fingerprint_algorithm":"%s","authored_diff_sha256":"%s","authored_diff_algorithm":"%s","dll_sha256":"%s","dll_validation":"%s","run_id":"%s","prereg_sha256":"%s","cell_id":"%s","replicate_id":"%s"}\n' \
    "$P" "$COMMIT" "$SOURCE_STATE" "$SOURCE_FINGERPRINT" "$SOURCE_FINGERPRINT_ALGORITHM" "$AUTHORED_DIFF_SHA" "$AUTHORED_DIFF_ALGORITHM" "$DLL_SHA" "$DLL_VALIDATION" "$RID" "$PREREG_SHA" "$CELL" "$REPLICATE" > "$STAGE/COMPLETE.json"
  ( cd "$STAGE" && find . -type f ! -name SHA256SUMS.txt -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS.txt )
  mv "$STAGE" "$FINAL"
  ( cd "$FINAL" && sha256sum -c SHA256SUMS.txt )
  "$PYTHON" -I "$(native_path "$SCRIPT_DIR/verify_capture.py")" "$(native_path "$FINAL/cap")" --require-rung-checksums \
    --expected-commit "$COMMIT" --expected-label "$P" \
    --expected-source-fingerprint "$SOURCE_FINGERPRINT" --expected-dll-sha256 "$DLL_SHA" \
    --expected-source-state "$SOURCE_STATE"
  measure_source
  [[ "$COMMIT" == "$INITIAL_COMMIT" && "$SOURCE_STATE" == "$INITIAL_SOURCE_STATE" &&
     "$SOURCE_FINGERPRINT" == "$INITIAL_SOURCE_FINGERPRINT" && "$AUTHORED_DIFF_SHA" == "$INITIAL_AUTHORED_DIFF_SHA" ]] || {
    echo "STOP: source state changed after publishing rung $P"; exit 8;
  }
  [[ "$(sha256sum "$DLL" | cut -c1-64)" == "$DLL_SHA" ]] || { echo "STOP: DLL changed after publishing rung $P"; exit 8; }
done

( cd "$OUT" && find . -type f ! -name SHA256SUMS.txt -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS.txt )
( cd "$OUT" && sha256sum -c SHA256SUMS.txt )
echo "REACH_R1B_DIAGNOSTIC PASS run=$RID rungs=$RUNG_CSV source_state=$SOURCE_STATE fingerprint=$SOURCE_FINGERPRINT"
