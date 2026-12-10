import os
import re
import sys

# Settings for this study. RISE and CREST each have their own copy of these
# scripts (studies/rise/scripts, studies/crest/scripts); the two copies are
# identical except for the STUDY block just below.
#
# Command-line use (for the shell scripts):
#   python config.py dataset                 -> RISE
#   python config.py root | bids | dicoms | logs | deface_status | unzip_dir
#   python config.py fmriprep ses-1 23.1.4   -> fMRIPrep output dir
#   python config.py sessions                -> ses-1 ses-2 ses-3

# ------------------------------------------------------------------ study ----
DATASET = "RISE"
STUDY = "/projects/b1108/studies/rise"

# Participant ID, as it appears in the zip name (sub-50231_ses-3_dicoms.zip)
# and the folder inside (ALLOY-RISE-50231-T5). The lookarounds stop it
# matching inside a longer number such as a date.
ID_REGEX = r"(?<!\d)(5\d{4})(?!\d)"

# The other study, only to catch its zips if one lands in this folder by
# mistake (by name or ID format). Nothing of the other study is ever read.
OTHER_STUDIES = {"CREST": r"(?<!\d)(1\d{5})(?!\d)"}

# ------------------------------------------------------------------ paths ----
# All derived from STUDY. Each can be overridden from the shell (used for
# testing): STUDY_ROOT, BIDS_DIR, DICOM_DIR, LOGS_DIR, FMRIPREP_BASE.
#
# ROOT          unused/ (series not kept), qc/, series_choices.tsv
# BIDS          the dataset fMRIPrep reads. Move the old converted data out
#               before the rerun: the scripts skip any session that already
#               has a T1w, so bids/ should hold only sourcedata/ to start.
# DICOMS        session zips, read only; inside the dataset, where BIDS
#               expects raw source files. Unzipped folders here work too.
# LOGS          manifests, Slurm output, repeats.tsv, pydeface errors.
#               Nothing needed to resume a run -- safe to clear any time.
# FMRIPREP_BASE <here>/fmriprep_<version>/ses-N/, version read from the
#               container, FreeSurfer in ses-N/freesurfer/.
ROOT = os.path.join(STUDY, "data", "raw", "neuroimaging")
BIDS = os.path.join(ROOT, "bids")
DICOMS = os.path.join(BIDS, "sourcedata")
LOGS = os.path.join(STUDY, "scripts", "logs")
FMRIPREP_BASE = os.path.join(STUDY, "data", "preprocessed", "neuroimaging")

# Where a zip is unpacked for conversion. None: a temporary folder in
# /scratch/$USER, deleted once dcm2niix is done -- the zip stays as the
# archive. Set a path to keep the unzipped copies there instead.
UNZIP_DIR = None

# ------------------------------------------------------------- protocol ----
# Timepoint as the study names it -> BIDS session.
SESSIONS = {"T1": "ses-1", "T3": "ses-2", "T5": "ses-3"}

# -------------------------------------------------------- series renaming ----
# Matched against dcm2niix output named '%n--%d--s%s--e%e', i.e.
#   <PatientName>--<SeriesDescription>--s<SeriesNumber>--e<echo>.nii.gz
# Patterns are anchored on '--' on both sides, so "cmrr_MID_run-1" does not
# also match "cmrr_MID_run-1_SBRef", and "SpinEchoFieldmap_AP" does not match
# "SpinEchoFieldmap_AP_REV".
#
# Rule forms:
#   ("one",  glob, suffix)  rename every match to sub-X_ses-Y_<suffix>
#   ("t1w",  glob, None)    T1w, numbered run-1, run-2, ... (the existing
#                           data always has run-1_T1w, even with one T1w)
#   ("fmap", glob, suffix)  fieldmap; gets <FMAP_ENTITY>-<task> for the bold
#                           run that follows it in series order (see below)
#
# Fieldmaps: the protocol runs SpinEchoFieldmap_AP/_AP_REV twice under the
# same names -- once before MID, once before chatroom. The names cannot tell
# them apart, so each fieldmap is assigned to the task of the first bold series
# acquired after it (by series number). Scans 6/7 -> mid, 12/14 -> chatroom.
#
# Task labels match the existing derivatives (task-chatroom_run-01 in the
# smoothing scripts). The scanner calls it "chat"; BIDS gets "chatroom".
#
# AP_REV is the reverse-direction fieldmap, i.e. dir-PA. On the BD2 data the
# sidecars confirmed it (_AP = PhaseEncodingDirection j-, _AP_REV = j), and
# 6_bids_metadata.py re-checks this for every subject here.
#
# The SBRef rules are harmless if those series were not exported; if they
# were, fMRIPrep uses them as the bold reference.
SERIES = [
    ("t1w", "*--t1_mpg_sag_0.8iso--*", None),
    ("one", "*--cmrr_MID_run-1--*", "task-mid_run-01_bold"),
    ("one", "*--cmrr_MID_run-1_SBRef--*", "task-mid_run-01_sbref"),
    ("one", "*--cmrr_MID_run-2--*", "task-mid_run-02_bold"),
    ("one", "*--cmrr_MID_run-2_SBRef--*", "task-mid_run-02_sbref"),
    ("one", "*--cmrr_chat_run-1--*", "task-chatroom_run-01_bold"),
    ("one", "*--cmrr_chat_run-1_SBRef--*", "task-chatroom_run-01_sbref"),
    ("fmap", "*--SpinEchoFieldmap_AP--*", "dir-AP_epi"),
    ("fmap", "*--SpinEchoFieldmap_AP_REV--*", "dir-PA_epi"),
]

# Full length of each bold run, in volumes. A repeated run shorter than this
# was aborted at the scanner; the renamer keeps the latest run that reaches
# it. From the XNAT file counts (MID 289, chat 390). CONFIRM for T5.
EXPECTED_VOLUMES = {"mid": 289, "chatroom": 390}

# Entity that ties a fieldmap to its task.
#   "acq"  -> acq-mid_dir-AP_epi   valid BIDS (default)
#   "task" -> task-mid_dir-AP_epi  what the older RISE sessions use; invalid
#             BIDS, works only because fMRIPrep runs with --skip_bids_validation
# fMRIPrep pairs fieldmaps with runs by IntendedFor, not by name, so either
# works for preprocessing.
FMAP_ENTITY = "acq"

# Converted but not kept. Listed so the renamer does not report them as
# unexpected; 3_deface.sh moves them (and anything else unmatched) to unused/.
IGNORED = ["*AAHead_Scout*"]

# What a complete session should end up with. Missing ones are reported.
EXPECTED = [
    "T1w",
    "task-mid_run-01_bold",
    "task-mid_run-02_bold",
    "task-chatroom_run-01_bold",
    FMAP_ENTITY + "-mid_dir-AP_epi",
    FMAP_ENTITY + "-mid_dir-PA_epi",
    FMAP_ENTITY + "-chatroom_dir-AP_epi",
    FMAP_ENTITY + "-chatroom_dir-PA_epi",
]


# ---------------------------------------------------------------- helpers ----
def root():
    return os.environ.get("STUDY_ROOT") or ROOT


def bids_dir():
    return os.environ.get("BIDS_DIR") or BIDS


def dicom_dir():
    return os.environ.get("DICOM_DIR") or DICOMS


def logs_dir():
    path = os.environ.get("LOGS_DIR") or LOGS
    os.makedirs(path, exist_ok=True)
    return path


def deface_status_dir():
    """Markers recording which T1ws are defaced. Kept with the QC images, not
    in logs/, so clearing logs can never cause a T1w to be defaced twice."""
    return os.path.join(root(), "qc", "deface", "status")


def fmriprep_out(ses, version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit("fMRIPrep version %r is not of the form ##.#.#" % version)
    base = os.environ.get("FMRIPREP_BASE") or FMRIPREP_BASE
    return os.path.join(base, "fmriprep_" + version, ses)


def check_session(ses):
    if ses not in SESSIONS.values():
        sys.exit("unknown session %r -- expected one of: %s"
                 % (ses, ", ".join(SESSIONS.values())))
    return ses


def check_sub(sub):
    sub = sub.replace("sub-", "")
    if not re.fullmatch(ID_REGEX, sub):
        sys.exit("%r is not a %s ID" % (sub, DATASET))
    return sub


if __name__ == "__main__":
    args = sys.argv[1:]
    simple = {"dataset": lambda: DATASET, "root": root, "bids": bids_dir,
              "dicoms": dicom_dir, "logs": logs_dir, "deface_status": deface_status_dir,
              "unzip_dir": lambda: os.environ.get("UNZIP_DIR") or UNZIP_DIR or "",
              "sessions": lambda: " ".join(SESSIONS.values())}
    if len(args) == 1 and args[0] in simple:
        print(simple[args[0]]())
    elif args[:1] == ["fmriprep"] and len(args) == 3:
        print(fmriprep_out(check_session(args[1]), args[2]))
    else:
        sys.exit("usage: config.py %s | fmriprep SES VERSION" % "|".join(simple))
