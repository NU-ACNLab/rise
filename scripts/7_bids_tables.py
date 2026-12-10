import argparse
import glob
import importlib
import json
import os
import re
import sys

import config

# The BIDS tables: participants.tsv, sub-X_sessions.tsv, sub-X_ses-Y_scans.tsv,
# and the .json files that describe their columns.
#
# Usage: python 7_bids_tables.py [--force]
#
# Run after conversion (the batch's final job runs it). Covers every subject
# and session in bids/; safe to rerun any time.
#
#   participants.tsv    participant_id, one row per subject in bids/
#   sub-X_sessions.tsv  session_id, acq_time (scan start, from the DICOM
#                       StudyDate + StudyTime in the session zip), timepoint
#   sub-X_ses-Y_scans.tsv  filename, acq_time (session date + each run's
#                       AcquisitionTime from its sidecar)
#
# Session start times are read from the zips only for sessions that don't
# have one yet, and carried forward after that -- so they survive the zips
# being moved or deleted. An existing scans.tsv is left alone unless --force.

identify = importlib.import_module("0_identify_dicoms")

SIDECARS = {
    "participants.json": {
        "participant_id": {"Description": "Participant identifier, sub-<study ID>"},
    },
    # At the dataset root, these apply to every sub-X_sessions.tsv and
    # sub-X_ses-Y_scans.tsv (BIDS inheritance).
    "sessions.json": {
        "session_id": {"Description": "Session identifier, ses-<N>"},
        "acq_time": {"Description": "Start of the scan session (DICOM StudyDate and "
                                    "StudyTime), local time"},
        "timepoint": {"Description": "Study timepoint of the session",
                      "Levels": {"T1": "first timepoint (ses-1)",
                                 "T3": "second timepoint (ses-2)",
                                 "T5": "third timepoint (ses-3)"}},
    },
    "scans.json": {
        "filename": {"Description": "Image file, relative to the session folder"},
        "acq_time": {"Description": "Acquisition start of the run (session date and "
                                    "the run's AcquisitionTime), local time"},
    },
}


def read_tsv(path):
    if not os.path.exists(path):
        return []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(header, line.rstrip("\n").split("\t"))) for line in fh
                if len(line.rstrip("\n").split("\t")) == len(header)]


def write_tsv(path, columns, rows):
    with open(path, "w") as fh:
        fh.write("\t".join(columns) + "\n")
        for r in rows:
            fh.write("\t".join(str(r.get(c, "n/a")) for c in columns) + "\n")


def acq_time(date, time):
    """BIDS datetime (2026-03-01T14:05:09) from DICOM StudyDate + StudyTime."""
    if not re.fullmatch(r"\d{8}", date or "") or not re.match(r"\d{6}", time or ""):
        return "n/a"
    return "%s-%s-%sT%s:%s:%s" % (date[:4], date[4:6], date[6:8], time[:2], time[2:4], time[4:6])


def sessions_of(bids, sub):
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(bids, "sub-" + sub, "ses-*"))
                  if os.path.isdir(p))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="rewrite existing scans.tsv files")
    args = ap.parse_args()

    bids = config.bids_dir()
    subjects = sorted(os.path.basename(p)[4:] for p in glob.glob(os.path.join(bids, "sub-*"))
                      if os.path.isdir(p))
    if not subjects:
        sys.exit("no converted subjects in %s" % bids)

    # --- sidecars and participants.tsv
    for name, content in SIDECARS.items():
        path = os.path.join(bids, name)
        if not os.path.exists(path):
            with open(path, "w") as fh:
                json.dump(content, fh, indent=4)
                fh.write("\n")
    write_tsv(os.path.join(bids, "participants.tsv"), ["participant_id"],
              [{"participant_id": "sub-" + s} for s in subjects])

    # --- session start times: keep what's recorded, read the zips for the rest
    previous = {}
    for sub in subjects:
        for r in read_tsv(os.path.join(bids, "sub-" + sub, "sub-%s_sessions.tsv" % sub)):
            if r.get("acq_time", "n/a") != "n/a":
                previous[(sub, r["session_id"])] = r["acq_time"]
    missing = [(sub, ses) for sub in subjects for ses in sessions_of(bids, sub)
               if (sub, ses) not in previous]
    found = {}
    if missing:
        print("reading scan times from the zips for %d session(s)" % len(missing))
        for r in identify.scan_all():
            if "?" not in (r["participant"], r["session"]):
                t = acq_time(r["study_date"], r["study_time"])
                if t != "n/a":
                    found.setdefault((r["participant"], r["session"]), t)
    times = {**found, **previous}

    # --- sessions.tsv
    timepoint = {v: k for k, v in config.SESSIONS.items()}
    no_time = []
    for sub in subjects:
        rows = []
        for ses in sessions_of(bids, sub):
            when = times.get((sub, ses), "n/a")
            if when == "n/a":
                no_time.append("sub-%s/%s" % (sub, ses))
            rows.append({"session_id": ses, "acq_time": when,
                         "timepoint": timepoint.get(ses, "n/a")})
        write_tsv(os.path.join(bids, "sub-" + sub, "sub-%s_sessions.tsv" % sub),
                  ["session_id", "acq_time", "timepoint"], rows)

    # --- scans.tsv
    wrote, kept, waiting = 0, 0, []
    for sub in subjects:
        for ses in sessions_of(bids, sub):
            sdir = os.path.join(bids, "sub-" + sub, ses)
            path = os.path.join(sdir, "sub-%s_%s_scans.tsv" % (sub, ses))
            if os.path.exists(path) and not args.force:
                kept += 1
                continue
            when = times.get((sub, ses), "n/a")
            if when == "n/a":
                waiting.append("sub-%s/%s" % (sub, ses))   # never write n/a dates for good
                continue
            date = when.split("T")[0]
            rows = []
            for nii in sorted(glob.glob(os.path.join(sdir, "*", "*.nii.gz"))):
                sidecar = nii[: -len(".nii.gz")] + ".json"
                t = None
                if os.path.exists(sidecar):
                    with open(sidecar) as fh:
                        t = json.load(fh).get("AcquisitionTime")
                rows.append({"filename": os.path.relpath(nii, sdir),
                             "acq_time": "%sT%s" % (date, t.split(".")[0]) if t else "n/a"})
            if rows:
                write_tsv(path, ["filename", "acq_time"], rows)
                wrote += 1

    print("%s: participants.tsv (%d subjects), sessions.tsv for each, scans.tsv "
          "%d written, %d already there" % (config.DATASET, len(subjects), wrote, kept))
    for label in no_time:
        print("  WARN no scan time found for %s (no zip identified for it?)" % label)
    for label in waiting:
        print("  WARN scans.tsv not written for %s -- no session date yet" % label)


if __name__ == "__main__":
    main()
