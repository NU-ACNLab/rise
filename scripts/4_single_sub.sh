#!/bin/bash
# Usage: 4_single_sub.sh SUB SES --src ZIP [--dry-run]
#
#   bash 4_single_sub.sh 50231 ses-3 \
#        --src /projects/b1108/studies/rise/data/raw/neuroimaging/bids/sourcedata/sub-50231_ses-3_dicoms.zip
#
# Full conversion for one subject/session. Fine to run directly on a compute
# node, or from the array job 5_wholedir.sh submits. Don't run on a login node.
#
# --dry-run converts, then shows what the renamer would do and stops there,
# leaving the raw dcm2niix files in place so you can inspect them. Delete
# bids/sub-SUB/SES before the real run (1_ refuses to convert on top of it).

SCRIPTS=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

SUB=$1
SES=$2
shift 2 2>/dev/null

DRY_RUN=""
SRC=""
while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN="--dry-run"; shift ;;
        --src) SRC=$2; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 1 ;;
    esac
done

if [ -z "$SUB" ] || [ -z "$SES" ] || [ -z "$SRC" ]; then
    echo "usage: $(basename "$0") SUB SES --src ZIP [--dry-run]" >&2
    exit 1
fi

source "$SCRIPTS/quest_env.sh"

bash   "$SCRIPTS/1_dic_to_nifti.sh"        "$SUB" "$SES" --src "$SRC" || exit 1
python "$SCRIPTS/2_nifti_to_bids_naming.py" "$SUB" "$SES" $DRY_RUN    || exit 1
[ -n "$DRY_RUN" ] && exit 0

bash   "$SCRIPTS/3_deface.sh"              "$SUB" "$SES" || exit 1
python "$SCRIPTS/6_bids_metadata.py"       "$SUB"
