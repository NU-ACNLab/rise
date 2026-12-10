#!/bin/bash
# Usage: 3_deface.sh SUB SES
#
# Sort renamed files into anat/ func/ fmap/, move everything no rule claimed
# (scouts, unmatched series, repeats not kept) into unused/sub-SUB/SES/, and
# deface every T1w.
#
# Defacing: pydeface writes to a temporary file, a QC image is drawn from the
# original and the defaced image (qc/deface/), and only then does the defaced
# file replace the T1w. Success is recorded as qc/deface/status/<T1w>.ok;
# pydeface's error output goes to the study's scripts/logs/deface/.
#
# A failure exits 1, so the Slurm task shows as FAILED. The T1w is left with
# no .ok marker, which is what the rest of the pipeline checks:
#   5_wholedir.sh queues it again (deface only, no reconversion)
#   8_fmriprep.sh refuses to run that session
#   slurm_finalize lists every T1w still waiting
#
# Safe to rerun: sorting is a no-op on a sorted session and a T1w with a .ok
# marker is never defaced twice.

SCRIPTS=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$SCRIPTS/quest_env.sh"

SUB=$1
SES=$2

if [ -z "$SUB" ] || [ -z "$SES" ]; then
    echo "usage: $(basename "$0") SUB SES" >&2
    exit 1
fi

ROOT=$(python "$SCRIPTS/config.py" root) || exit 1
MARKS=$(python "$SCRIPTS/config.py" deface_status) || exit 1
DLOGS=$(python "$SCRIPTS/config.py" logs)/deface
QC=$ROOT/qc/deface
BIDS=$(python "$SCRIPTS/config.py" bids) || exit 1
BASE=$BIDS/sub-$SUB/$SES
UNUSED=$ROOT/unused/sub-$SUB/$SES

if [ ! -d "$BASE" ]; then
    echo "no such session: $BASE" >&2
    exit 1
fi

shopt -s nullglob
mkdir -p "$BASE"/anat "$BASE"/func "$BASE"/fmap

for F in "$BASE"/*_T1w.*;                  do mv "$F" "$BASE"/anat/; done
for F in "$BASE"/*_bold.* "$BASE"/*_sbref.*; do mv "$F" "$BASE"/func/; done
for F in "$BASE"/*_epi.*;                  do mv "$F" "$BASE"/fmap/; done

# Raw dcm2niix names ('--') left at the session top level were not renamed.
# Only those -- scans.tsv also lives here.
LEFT=()
for F in "$BASE"/*--*; do [ -f "$F" ] && LEFT+=("$F"); done
if [ ${#LEFT[@]} -gt 0 ]; then
    mkdir -p "$UNUSED"
    mv "${LEFT[@]}" "$UNUSED"/
    echo "Moved ${#LEFT[@]} unrenamed file(s) to $UNUSED"
fi

mkdir -p "$MARKS" "$DLOGS" "$QC"
STATUS=0
for T1W in "$BASE"/anat/*_T1w.nii.gz; do
    NAME=$(basename "$T1W" .nii.gz)
    if [ -f "$MARKS/$NAME.ok" ]; then
        echo "Already defaced: $NAME"
        continue
    fi

    echo "Defacing $NAME"
    DEFACED=$(mktemp -u "${T1W%.nii.gz}_defaced_XXXXXX").nii.gz
    if pydeface --force --outfile "$DEFACED" "$T1W" > "$DLOGS/$NAME.log" 2>&1 \
       && [ -s "$DEFACED" ]; then
        # QC is drawn before the original is replaced -- the red overlay is
        # original minus defaced. A QC failure doesn't undo the defacing.
        python "$SCRIPTS/deface_qc.py" "$T1W" "$DEFACED" "$QC/$NAME.png" \
            || echo "WARNING: QC image failed for $NAME -- defacing itself succeeded" >&2
        mv "$DEFACED" "$T1W"
        date "+%Y-%m-%d %H:%M:%S" > "$MARKS/$NAME.ok"
        rm -f "$DLOGS/$NAME.log"
    else
        rm -f "$DEFACED"
        echo "ERROR: pydeface failed for $NAME -- see $DLOGS/$NAME.log" >&2
        echo "       (is FSL loaded? check FSL_MODULE in quest_env.sh)" >&2
        STATUS=1
    fi
done
shopt -u nullglob
exit $STATUS
