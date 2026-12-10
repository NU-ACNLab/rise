#!/bin/bash
# Usage: 8_fmriprep.sh SES [SUB ...] [--dry-run]
#
#   bash 8_fmriprep.sh ses-2               # every ses-2 subject not yet done
#   bash 8_fmriprep.sh ses-1 50231 50232   # just these
#   bash 8_fmriprep.sh ses-1 --dry-run     # list who would run, submit nothing
#
# Run from a login node. Submits one Slurm array task per subject.
#
# Output: preprocessed/neuroimaging/fmriprep_<version>/<SES>/, version read
# from the container. One session at a time: --session-label picks the
# session and --subject-anatomical-reference sessionwise (fMRIPrep 25.2+)
# processes it on its own T1w. That matters at T1/T3/T5: otherwise fMRIPrep
# would build one anatomical from every session, across years of adolescent
# growth.
#
# "Done" means fmriprep_<version>/<SES>/sub-X.html exists. Delete it to rerun
# a subject. A new fMRIPrep version starts a new folder, so nothing counts as
# done in it yet.

SCRIPTS=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$SCRIPTS/quest_env.sh"

SES=""; SUBS=(); DRY_RUN=""
for ARG in "$@"; do
    case "$ARG" in
        --dry-run) DRY_RUN=1 ;;
        ses-*) SES=$ARG ;;
        -*) echo "unknown option: $ARG" >&2; exit 1 ;;
        *) SUBS+=("${ARG#sub-}") ;;
    esac
done

if [ -z "$SES" ]; then
    echo "usage: $(basename "$0") SES [SUB ...] [--dry-run]" >&2
    exit 1
fi
DATASET=$(python "$SCRIPTS/config.py" dataset) || exit 1

ROOT=$(python "$SCRIPTS/config.py" root) || exit 1
BIDS=$(python "$SCRIPTS/config.py" bids) || exit 1
LOGS=$(python "$SCRIPTS/config.py" logs) || exit 1
MARKS=$(python "$SCRIPTS/config.py" deface_status) || exit 1
mkdir -p "$LOGS"

for F in "$FMRIPREP_SIF" "$FS_LICENSE"; do
    [ -f "$F" ] || { echo "missing: $F (set it in quest_env.sh)" >&2; exit 1; }
done

# The output folder is named for the fMRIPrep version inside the container,
# read from the image itself rather than trusted from its file name.
command -v singularity >/dev/null 2>&1 || module load singularity/latest >/dev/null 2>&1
fmriprep_version() {
    local v
    v=$(singularity inspect --labels "$1" 2>/dev/null \
        | grep -i 'org.label-schema.version' | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
    [ -n "$v" ] || v=$(singularity exec --cleanenv "$1" fmriprep --version 2>/dev/null \
        | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
    [ -n "$v" ] || return 1
    echo "$v"
}
VERSION=$(fmriprep_version "$FMRIPREP_SIF") || {
    echo "could not read the fMRIPrep version from $FMRIPREP_SIF" >&2; exit 1; }
NAMED=$(basename "$FMRIPREP_SIF" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
if [ -n "$NAMED" ] && [ "$NAMED" != "$VERSION" ]; then
    echo "WARNING: $(basename "$FMRIPREP_SIF") contains fMRIPrep $VERSION, not $NAMED -- using $VERSION" >&2
fi
OUT=$(python "$SCRIPTS/config.py" fmriprep "$SES" "$VERSION") || exit 1
mkdir -p "$OUT"

# Session label for --session-label (ses-1 -> 1).
N=${SES#ses-}

# Who to run: every subject with bold in this session, minus finished ones.
if [ ${#SUBS[@]} -eq 0 ]; then
    shopt -s nullglob
    for D in "$BIDS"/sub-*/"$SES"/func; do
        BOLD=("$D"/*_bold.nii.gz)
        [ ${#BOLD[@]} -gt 0 ] || continue
        S=$(basename "$(dirname "$(dirname "$D")")"); S=${S#sub-}
        [ -f "$OUT/sub-$S.html" ] && continue
        SUBS+=("$S")
    done
    shopt -u nullglob
fi

# Only defaced anatomicals go into fMRIPrep: defacing a T1w after the fact
# would leave the outputs built from an image that no longer exists.
READY=()
for S in "${SUBS[@]}"; do
    shopt -s nullglob
    T1WS=("$BIDS/sub-$S/$SES/anat/"*_T1w.nii.gz)
    shopt -u nullglob
    OK=1
    [ ${#T1WS[@]} -gt 0 ] || { echo "Skip sub-$S: no T1w in $SES"; OK=0; }
    for T in "${T1WS[@]}"; do
        [ -f "$MARKS/$(basename "$T" .nii.gz).ok" ] \
            || { echo "Skip sub-$S: $(basename "$T") not defaced yet"; OK=0; }
    done
    [ $OK -eq 1 ] && READY+=("$S")
done
SUBS=("${READY[@]}")

if [ ${#SUBS[@]} -eq 0 ]; then
    echo "nothing to run for $DATASET $SES"
    exit 0
fi

LIST=$LOGS/fmriprep_${SES}_$(date +%Y%m%d_%H%M%S).txt
printf '%s\n' "${SUBS[@]}" > "$LIST"
echo "$DATASET $SES: ${#SUBS[@]} subject(s), fMRIPrep $VERSION -> $OUT"
printf '  sub-%s\n' "${SUBS[@]}"

[ -n "$DRY_RUN" ] && { echo "dry run -- nothing submitted"; exit 0; }

JOB=$(sbatch --parsable \
      --account="$QUEST_ACCOUNT" --partition="$FMRIPREP_PARTITION" \
      --array=1-${#SUBS[@]} \
      --job-name="fmriprep_${DATASET}_${SES}" \
      --output="$LOGS/fmriprep_${SES}_%A_%a.log" \
      --mail-type=FAIL --mail-user="$MAIL_USER" \
      "$SCRIPTS/slurm_fmriprep.sbatch" "$BIDS" "$OUT" "$N" "$LIST") || exit 1
echo "Submitted array $JOB. Logs: $LOGS/fmriprep_${SES}_${JOB}_*.log"
