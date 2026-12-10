#!/bin/bash
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=64G
#SBATCH --time=48:00:00
#
# One array task = one subject, one session. Submitted by 8_fmriprep.sh.
# Usage (from 8_): sbatch --array=1-N slurm_fmriprep.sbatch BIDS OUT SES_LABEL LIST
#
# The session is selected with --session-label, and processed on its own
# anatomy with --subject-anatomical-reference sessionwise (fMRIPrep 25.2+):
# each session's T1w is used only for that session.
#
# The earlier scripts asked for no CPUs, so Slurm gave each job one and
# fMRIPrep ran single-threaded. Eight cuts wall time several-fold.

BIDS=$1
OUT=$2
SES_LABEL=$3
LIST=$4

# Output spaces, as in the original ses-3 script. Same for every session and
# both datasets, so outputs line up across timepoints.
OUTPUT_SPACES=${OUTPUT_SPACES:-"MNI152NLin6Asym MNI152NLin2009cAsym"}

SUB=$(sed -n "${SLURM_ARRAY_TASK_ID}p" "$LIST")
WORK=$OUT/work/sub-$SUB          # per subject, so array tasks never share one

# FreeSurfer goes directly in the session's fMRIPrep folder,
# fmriprep_<version>/ses-N/freesurfer/sub-X/, instead of fMRIPrep's default
# ses-N/sourcedata/freesurfer/. Shared by the subjects of that session (a
# normal FreeSurfer SUBJECTS_DIR); reruns find a subject there and skip the
# FreeSurfer steps already done.
FS_DIR=$OUT/freesurfer
mkdir -p "$WORK" "$FS_DIR"

module purge
module load singularity/latest

echo "sub-$SUB  $(basename "$OUT")  on $(hostname)  $(date)"
echo "image: $FMRIPREP_SIF"

# Bind each path the container needs -- they may sit on different projects.
BINDS=()
for P in "$BIDS" "$OUT" "$(dirname "$FS_LICENSE")"; do
    BINDS+=(-B "$P:$P")
done

singularity run --cleanenv "${BINDS[@]}" "$FMRIPREP_SIF" \
    "$BIDS" "$OUT" participant \
    --participant-label "$SUB" \
    --session-label "$SES_LABEL" \
    --subject-anatomical-reference sessionwise \
    --fs-license-file "$FS_LICENSE" \
    --fs-subjects-dir "$FS_DIR" \
    --output-spaces $OUTPUT_SPACES \
    --nprocs "$SLURM_CPUS_PER_TASK" --omp-nthreads "$SLURM_CPUS_PER_TASK" \
    --mem-mb 60000 \
    --skip_bids_validation \
    -w "$WORK"
STATUS=$?

# Sanity check: the version fMRIPrep records in its output must match the
# folder name it was written to.
WROTE=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['GeneratedBy'][0]['Version'])" \
        "$OUT/dataset_description.json" 2>/dev/null)
FOLDER=$(basename "$(dirname "$OUT")"); FOLDER=${FOLDER#fmriprep_}
if [ -n "$WROTE" ] && [ "${WROTE%%[+-]*}" != "$FOLDER" ]; then
    echo "WARNING: output says fMRIPrep $WROTE but folder is fmriprep_$FOLDER" >&2
fi

# Clean up the work dir only on success; keep it to debug or resume a crash.
if [ $STATUS -eq 0 ] && [ -f "$OUT/sub-$SUB.html" ]; then
    rm -rf "$WORK"
    echo "done, work dir removed"
else
    echo "fMRIPrep exited $STATUS -- work dir kept at $WORK"
fi
exit $STATUS
