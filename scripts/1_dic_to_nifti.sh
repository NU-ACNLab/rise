#!/bin/bash
# Usage: 1_dic_to_nifti.sh SUB SES --src ZIP_OR_DIR
#
# DICOM -> NIfTI for one scan session, into bids/sub-SUB/SES/ with raw
# dcm2niix names. 2_nifti_to_bids_naming.py renames them.
#
# --src is normally the session zip in bids/sourcedata. Step one is unzipping
# it -- into a temporary folder in /scratch/$USER that is deleted when this
# script exits (set UNZIP_DIR in config.py to keep the copies). An
# already-unzipped folder also works.
#
# Inside, each series is <n>/DICOM/*. dcm2niix is run once per directory that
# directly holds files, so any nesting works.

SCRIPTS=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
source "$SCRIPTS/quest_env.sh"

SUB=$1
SES=$2
shift 2 2>/dev/null

SRC=""
while [ $# -gt 0 ]; do
    case "$1" in
        --src) SRC=$2; shift 2 ;;
        *) echo "unknown option: $1" >&2; exit 1 ;;
    esac
done

if [ -z "$SUB" ] || [ -z "$SES" ] || [ -z "$SRC" ]; then
    echo "usage: $(basename "$0") SUB SES --src ZIP" >&2
    exit 1
fi

DATASET=$(python "$SCRIPTS/config.py" dataset) || exit 1
ROOT=$(python "$SCRIPTS/config.py" root) || exit 1

if [ ! -e "$SRC" ]; then
    echo "no such zip or folder: $SRC" >&2
    exit 1
fi

BIDS=$(python "$SCRIPTS/config.py" bids) || exit 1
OUTPUT=$BIDS/sub-$SUB/$SES
mkdir -p "$OUTPUT"

echo "Dataset: $DATASET  Subject: $SUB  Session: $SES"
echo "Source:  $SRC"

# Refuse to convert on top of an earlier attempt: dcm2niix would add a/b
# suffixes to clashing names and the renamer would then see doubled series.
shopt -s nullglob
EXISTING=("$OUTPUT"/*.nii.gz "$OUTPUT"/*/*.nii.gz)
shopt -u nullglob
if [ ${#EXISTING[@]} -gt 0 ]; then
    echo "$OUTPUT already has ${#EXISTING[@]} NIfTI file(s) -- remove it to reconvert" >&2
    exit 1
fi

# Step 1: unzip.
if [ -f "$SRC" ]; then
    KEEP=$(python "$SCRIPTS/config.py" unzip_dir)
    if [ -n "$KEEP" ]; then
        DICOM_DIR=$KEEP/$(basename "${SRC%.zip}")
        mkdir -p "$DICOM_DIR"
    else
        SCRATCH=/scratch/$USER
        [ -d "$SCRATCH" ] && [ -w "$SCRATCH" ] || SCRATCH=${TMPDIR:-/tmp}
        DICOM_DIR=$(mktemp -d "$SCRATCH/unzip_${SUB}_${SES}.XXXXXX") || exit 1
        trap 'rm -rf "$DICOM_DIR"' EXIT
    fi
    echo "Unzipping $(basename "$SRC") -> $DICOM_DIR"
    if command -v unzip >/dev/null 2>&1; then
        unzip -q -o "$SRC" -d "$DICOM_DIR" || { echo "unzip failed: $SRC" >&2; exit 1; }
    else
        python -m zipfile -e "$SRC" "$DICOM_DIR" || { echo "unzip failed: $SRC" >&2; exit 1; }
    fi
    SRC=$DICOM_DIR
fi

# Step 2: one dcm2niix call per series directory. A series dcm2niix cannot use -- the
# PhoenixZIPReport (series 99, a protocol dump with no images) -- fails on its
# own without aborting the subject.
FAILED=()
while IFS= read -r DIR; do
    if ! dcm2niix -b y -z y -w 1 -f '%n--%d--s%s--e%e' -o "$OUTPUT" "$DIR" >/dev/null; then
        FAILED+=("${DIR#$SRC/}")
    fi
done < <(find "$SRC" -type f ! -name '.*' -printf '%h\n' | sort -u)

shopt -s nullglob
PRODUCED=("$OUTPUT"/*.nii.gz)
shopt -u nullglob

echo "Converted ${#PRODUCED[@]} NIfTI file(s)"
[ ${#FAILED[@]} -gt 0 ] && echo "No images in: ${FAILED[*]}"

if [ ${#PRODUCED[@]} -eq 0 ]; then
    echo "no NIfTI produced for sub-$SUB $SES -- aborting" >&2
    exit 1
fi
