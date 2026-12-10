#!/bin/bash
# Usage: 5_wholedir.sh [SES] [--local]
#
# Convert every not-yet-converted session zip in bids/sourcedata/.
#
#   bash 5_wholedir.sh            # everything, as a Slurm array job
#   bash 5_wholedir.sh ses-2      # only T3 sessions
#   bash 5_wholedir.sh --local    # serially, in this shell (use an
#                                      # interactive compute node, not a login node)
#
# Run it from a Quest login node. It works out who and when each zip is from
# its name and one header read from inside it (0_identify_dicoms.py), writes the to-do list,
# submits one array task per session, and queues a final job that refreshes
# the sidecar metadata and the BIDS tables (participants/sessions/scans.tsv)
# once all tasks end.
#
# Sessions already converted are skipped, unless their T1w was never defaced
# successfully -- those are queued for defacing only. Also skips zips 0_ could not
# identify, duplicate copies of a study, and sub/ses claimed by two scans.

SCRIPTS=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$SCRIPTS/quest_env.sh"

SES_FILTER=""
LOCAL=""
for ARG in "$@"; do
    case "$ARG" in
        --local) LOCAL=1 ;;
        ses-*) SES_FILTER=$ARG ;;
        -*) echo "unknown option: $ARG" >&2; exit 1 ;;
        *) echo "unknown argument: $ARG" >&2; exit 1 ;;
    esac
done

DATASET=$(python "$SCRIPTS/config.py" dataset) || exit 1

ROOT=$(python "$SCRIPTS/config.py" root) || exit 1
DICOMS=$(python "$SCRIPTS/config.py" dicoms) || exit 1
BIDS=$(python "$SCRIPTS/config.py" bids) || exit 1
LOGS=$(python "$SCRIPTS/config.py" logs) || exit 1
MARKS=$(python "$SCRIPTS/config.py" deface_status) || exit 1
mkdir -p "$LOGS"

STAMP=$(date +%Y%m%d_%H%M%S)
MANIFEST=$LOGS/manifest_$STAMP.tsv
TODO=$LOGS/todo_$STAMP.tsv

echo "Identifying DICOM folders..."
python "$SCRIPTS/0_identify_dicoms.py" --tsv "$MANIFEST" >/dev/null || exit 1

: > "$TODO"
SEEN=""
# Columns: folder participant session study_date study_time n_files patient_id
#          patient_name study_description study_uid flags
# 0_ never writes an empty field, so IFS=tab splits cleanly.
while IFS=$'\t' read -r FOLDER SUB SES DATE STIME NFILES PID PNAME SDESC STUDY_UID FLAGS; do
    [ -z "$FOLDER" ] && continue

    if [ "$SUB" = "?" ] || [ "$SES" = "?" ]; then
        echo "Skip $FOLDER: not identified ($FLAGS)"
        continue
    fi
    [ -n "$SES_FILTER" ] && [ "$SES" != "$SES_FILTER" ] && continue

    case "$FLAGS" in
        *CONFLICT*) echo "Skip $FOLDER: $FLAGS"; continue ;;
    esac
    case " $SEEN " in
        *" $STUDY_UID "*) echo "Skip $FOLDER: duplicate of a study already queued"; continue ;;
    esac
    SEEN="$SEEN $STUDY_UID"

    # Converted already? Then only defacing may be outstanding.
    shopt -s nullglob
    T1WS=("$BIDS/sub-$SUB/$SES/anat/"*_T1w.nii.gz)
    shopt -u nullglob
    if [ ${#T1WS[@]} -gt 0 ]; then
        UNDEFACED=0
        for T in "${T1WS[@]}"; do
            [ -f "$MARKS/$(basename "$T" .nii.gz).ok" ] || UNDEFACED=1
        done
        if [ $UNDEFACED -eq 1 ]; then
            echo "Queue sub-$SUB $SES: converted, defacing outstanding"
            printf '%s\t%s\t%s\t%s\n' "$SUB" "$SES" "$DICOMS/$FOLDER" deface >> "$TODO"
        fi
        continue
    fi

    # Converted, but no T1w kept: a repeated T1w waiting for a visual QC pick
    # (see repeats.tsv). Reconverting would fail on the files already there.
    shopt -s nullglob
    DONE=("$BIDS/sub-$SUB/$SES/"*/*.nii.gz "$BIDS/sub-$SUB/$SES/"*.nii.gz)
    shopt -u nullglob
    if [ ${#DONE[@]} -gt 0 ]; then
        echo "Skip sub-$SUB $SES: converted, no T1w kept -- T1w choice pending (repeats.tsv)"
        continue
    fi

    printf '%s\t%s\t%s\t%s\n' "$SUB" "$SES" "$DICOMS/$FOLDER" convert >> "$TODO"
done < <(tail -n +2 "$MANIFEST")

N=$(wc -l < "$TODO" | tr -d ' ')
echo
echo "$N session(s) to convert (list: $TODO)"
[ "$N" -eq 0 ] && exit 0

if [ -n "$LOCAL" ]; then
    while IFS=$'\t' read -r SUB SES SRC MODE; do
        echo; echo "=== sub-$SUB $SES ($MODE) ==="
        if [ "$MODE" = deface ]; then
            bash "$SCRIPTS/3_deface.sh" "$SUB" "$SES"
        else
            bash "$SCRIPTS/4_single_sub.sh" "$SUB" "$SES" --src "$SRC"
        fi
    done < "$TODO"
    bash "$SCRIPTS/slurm_finalize.sbatch" "$SCRIPTS"
    exit 0
fi

SBATCH_COMMON=(--account="$QUEST_ACCOUNT" --partition="$QUEST_PARTITION")

JOB=$(sbatch --parsable "${SBATCH_COMMON[@]}" \
      --array=1-"$N" \
      --job-name="${DATASET}_convert" \
      --output="$LOGS/convert_%A_%a.log" \
      "$SCRIPTS/slurm_convert.sbatch" "$SCRIPTS" "$TODO") || exit 1
echo "Submitted conversion array $JOB ($N tasks)"

FINAL=$(sbatch --parsable "${SBATCH_COMMON[@]}" \
        --dependency=afterany:"$JOB" \
        --job-name="${DATASET}_finalize" \
        --output="$LOGS/finalize_%j.log" \
        "$SCRIPTS/slurm_finalize.sbatch" "$SCRIPTS") || exit 1
echo "Submitted finalize job $FINAL (runs after the array)"
echo "Logs: $LOGS"
