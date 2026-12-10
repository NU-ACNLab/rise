#!/bin/bash
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=8G
#SBATCH --time=01:30:00
#
# One array task = one scan session. Submitted by 5_wholedir.sh, which passes
# --account/--partition and the to-do list; not meant to be run by hand.
#
# Usage (from 5_): sbatch --array=1-N slurm_convert.sbatch SCRIPTS TODO_TSV
#
# SCRIPTS is passed in because Slurm runs a spooled copy of this file, so it
# cannot find its own directory.

SCRIPTS=$1
TODO=$2
DATASET=$(python "$SCRIPTS/config.py" dataset) || exit 1

LINE=$(sed -n "${SLURM_ARRAY_TASK_ID}p" "$TODO")
IFS=$'\t' read -r SUB SES SRC MODE <<< "$LINE"

echo "task $SLURM_ARRAY_TASK_ID: $DATASET sub-$SUB $SES ($MODE) from $SRC on $(hostname)"
if [ "$MODE" = deface ]; then
    bash "$SCRIPTS/3_deface.sh" "$SUB" "$SES"
else
    bash "$SCRIPTS/4_single_sub.sh" "$SUB" "$SES" --src "$SRC"
fi
