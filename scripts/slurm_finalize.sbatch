#!/bin/bash
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=4G
#SBATCH --time=00:30:00
#
# Runs once after every conversion task has finished: dataset-level files that
# a parallel array cannot safely write from many tasks at once.
#
# Usage (from 5_): sbatch --dependency=afterany:JOB slurm_finalize.sbatch SCRIPTS
# Also safe to run by hand any time:  bash slurm_finalize.sbatch

SCRIPTS=${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}
source "$SCRIPTS/quest_env.sh"

python "$SCRIPTS/6_bids_metadata.py"
python "$SCRIPTS/7_bids_tables.py"

ROOT=$(python "$SCRIPTS/config.py" root)
MARKS=$(python "$SCRIPTS/config.py" deface_status)
LOGS=$(python "$SCRIPTS/config.py" logs)
BIDS=$(python "$SCRIPTS/config.py" bids)

# Defacing: a contact sheet per session to review, and anything still waiting.
for SES in $(python "$SCRIPTS/config.py" sessions); do
    python "$SCRIPTS/deface_qc.py" --sheet "$ROOT/qc/deface" "$SES" \
           "$ROOT/qc/deface/deface_contact_sheet_$SES.png"
done

shopt -s nullglob
WAITING=()
for T in "$BIDS"/sub-*/ses-*/anat/*_T1w.nii.gz; do
    [ -f "$MARKS/$(basename "$T" .nii.gz).ok" ] || WAITING+=("$(basename "$T" .nii.gz)")
done
if [ ${#WAITING[@]} -gt 0 ]; then
    echo
    echo "${#WAITING[@]} T1w NOT defaced (rerun 5_wholedir.sh to retry; errors in $LOGS/deface/):"
    printf '  %s\n' "${WAITING[@]}"
fi
