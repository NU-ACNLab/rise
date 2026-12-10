import argparse
import glob
import json
import os
import re
import sys

import config

# Sidecar metadata fMRIPrep needs and dcm2niix does not write, plus checks.
#
# Usage: python 6_bids_metadata.py [SUB ...] [--dry-run] [--force]
#
#   python 6_bids_metadata.py                   # whole dataset
#   python 6_bids_metadata.py 50123             # one subject, every session
#   python 6_bids_metadata.py --dry-run         # report only
#
# Writes:
#   IntendedFor  in every fieldmap: acq-<task> fieldmaps (or task-<task>, as
#                the older sessions name them) point at that task's bold runs
#                in the same session; a fieldmap with neither points at every
#                bold run in the session. Without it fMRIPrep skips
#                distortion correction and does not say so loudly.
#   TaskName     in every bold sidecar (BIDS requires it).
#   dataset_description.json, if the dataset has none.
#
# (participants.tsv, sessions.tsv and scans.tsv are 7_bids_tables.py.)
#
# Existing values are left alone unless --force, so running this over the
# whole dataset never rewrites subjects converted by the older pipeline.
#
# Checks (read-only, every subject): PhaseEncodingDirection / TotalReadoutTime
# / RepetitionTime / SliceTiming present, each fieldmap pair has opposite
# polarity, dir-AP is j- and dir-PA is j (the UCL swap in BD2 was exactly this),
# fieldmap and bold share a PE axis, and every bold run has a fieldmap.
# Exits 1 on any ERROR.

ERROR, WARN = "ERROR", "WARN"


def load(path):
    with open(path) as fh:
        return json.load(fh)


def save(path, data):
    with open(path, "w") as fh:
        json.dump(data, fh, indent=4)
        fh.write("\n")


class Run:
    def __init__(self, dataset, dry_run, force):
        self.bids = config.bids_dir()
        self.dataset = dataset
        self.dry_run, self.force = dry_run, force
        self.log = []

    def note(self, kind, msg):
        self.log.append((kind, msg))

    def set_keys(self, path, updates, label):
        data = load(path)
        changed = {k: v for k, v in updates.items()
                   if (k not in data or self.force) and data.get(k) != v}
        if not changed:
            return
        data.update(changed)
        if not self.dry_run:
            save(path, data)
        self.note(label, os.path.relpath(path, self.bids))

    # ------------------------------------------------------------ writers --
    def dataset_description(self):
        path = os.path.join(self.bids, "dataset_description.json")
        if os.path.exists(path):
            return
        if not self.dry_run:
            save(path, {"Name": self.dataset, "BIDSVersion": "1.8.0",
                        "DatasetType": "raw"})
        self.note("wrote", "dataset_description.json")

    def task_names(self, sub, ses):
        for path in sorted(glob.glob(os.path.join(self.bids, sub, ses, "func", "*_bold.json"))):
            m = re.search(r"_task-([^_]+)_", os.path.basename(path))
            if m:
                self.set_keys(path, {"TaskName": m.group(1)}, "TaskName")

    def intended_for(self, sub, ses):
        func = os.path.join(self.bids, sub, ses, "func")
        bolds = sorted(glob.glob(os.path.join(func, "*_bold.nii.gz")))
        rel = lambda p: "%s/func/%s" % (ses, os.path.basename(p))   # noqa: E731

        fmaps = sorted(glob.glob(os.path.join(self.bids, sub, ses, "fmap", "*_epi.json")))
        # Untied fieldmaps (no acq/task) get every bold run, but only as a
        # complete AP+PA pair. A lone PA -- the extra dir-PA_run-N scans in the
        # older ses-3 data -- is left alone rather than guessed at.
        untied = [p for p in fmaps if not re.search(r"_(?:acq|task)-", os.path.basename(p))]
        untied_dirs = {re.search(r"_dir-([^_]+)_", os.path.basename(p)).group(1)
                       for p in untied if "_dir-" in p}
        for path in fmaps:
            m = re.search(r"_(?:acq|task)-([^_]+)_", os.path.basename(path))
            if m:
                targets = [rel(b) for b in bolds if "_task-%s_" % m.group(1) in b]
            elif untied_dirs >= {"AP", "PA"} and len(untied) == 2:
                targets = [rel(b) for b in bolds]
            else:
                if "IntendedFor" not in load(path):
                    self.note(WARN, "%s/%s %s is not tied to a task and has no AP/PA "
                              "partner -- IntendedFor not written" % (sub, ses, os.path.basename(path)))
                continue
            if not targets:
                self.note(WARN, "%s/%s %s points at no bold run"
                          % (sub, ses, os.path.basename(path)))
                continue
            self.set_keys(path, {"IntendedFor": targets}, "IntendedFor")

    # ------------------------------------------------------------- checks --
    def check(self, sub, ses):
        where = "%s/%s" % (sub, ses)
        func = os.path.join(self.bids, sub, ses, "func")
        fmap = os.path.join(self.bids, sub, ses, "fmap")

        bold_axes = {}
        for path in sorted(glob.glob(os.path.join(func, "*_bold.json"))):
            data, name = load(path), os.path.basename(path)
            for key in ("RepetitionTime", "PhaseEncodingDirection"):
                if key not in data:
                    self.note(ERROR, "%s %s has no %s" % (where, name, key))
            if "TotalReadoutTime" not in data and "EffectiveEchoSpacing" not in data:
                self.note(ERROR, "%s %s has no TotalReadoutTime -- no SDC possible" % (where, name))
            if "SliceTiming" not in data:
                self.note(WARN, "%s %s has no SliceTiming -- fMRIPrep skips STC" % (where, name))
            task = re.search(r"_task-([^_]+)_", name)
            if task and "PhaseEncodingDirection" in data:
                bold_axes.setdefault(task.group(1), set()).add(data["PhaseEncodingDirection"][0])

        # group fieldmaps by acq
        pairs = {}
        for path in sorted(glob.glob(os.path.join(fmap, "*_epi.json"))):
            name = os.path.basename(path)
            acq = re.search(r"_(?:acq|task)-([^_]+)_", name)
            d = re.search(r"_dir-([^_]+)_", name)
            run_ = re.search(r"_run-(\d+)_", name)
            key = acq.group(1) if acq else ("run-" + run_.group(1) if run_ else "")
            pairs.setdefault(key, {})[d.group(1) if d else "?"] = (name, load(path))

        covered = set()
        for acq, dirs in sorted(pairs.items()):
            label = acq if acq else "(untied)"
            if acq.startswith("run-") and len(dirs) == 1:
                continue        # lone legacy dir-X_run-N: reported by intended_for
            if set(dirs) != {"AP", "PA"}:
                self.note(ERROR, "%s fieldmap %s has dirs %s, need AP and PA"
                          % (where, label, sorted(dirs)))
                continue
            pe = {d: info.get("PhaseEncodingDirection") for d, (_, info) in dirs.items()}
            if None in pe.values():
                self.note(ERROR, "%s fieldmap %s missing PhaseEncodingDirection" % (where, label))
                continue
            if pe["AP"][0] != pe["PA"][0] or pe["AP"] == pe["PA"]:
                self.note(ERROR, "%s fieldmap %s: AP=%s PA=%s are not opposite polarity"
                          % (where, label, pe["AP"], pe["PA"]))
                continue
            if pe["AP"] != "j-":
                self.note(WARN, "%s fieldmap %s: dir-AP is %s (expected j-) -- AP/PA "
                          "labels may be swapped" % (where, label, pe["AP"]))
            for d, (name, info) in dirs.items():
                if "TotalReadoutTime" not in info:
                    self.note(ERROR, "%s %s has no TotalReadoutTime" % (where, name))
            tasks = [acq] if acq and not acq.startswith("run-") else list(bold_axes)
            for t in tasks:
                if t in bold_axes and pe["AP"][0] not in bold_axes[t]:
                    self.note(ERROR, "%s fieldmap %s PE axis %s != task-%s bold axis %s"
                              % (where, label, pe["AP"][0], t, sorted(bold_axes[t])))
                covered.add(t)

        for t in sorted(set(bold_axes) - covered):
            self.note(WARN, "%s task-%s has no fieldmap -- no distortion correction" % (where, t))


def subjects(bids, requested, dataset):
    found = sorted(os.path.basename(p) for p in glob.glob(os.path.join(bids, "sub-*"))
                   if os.path.isdir(p))
    if not requested:
        return found
    wanted = ["sub-" + s.replace("sub-", "") for s in requested]
    missing = [w for w in wanted if w not in found]
    if missing:
        sys.exit("not in %s bids/: %s" % (dataset, ", ".join(missing)))
    return wanted


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("subjects", nargs="*")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true",
                    help="overwrite existing IntendedFor/TaskName")
    args = ap.parse_args()

    dataset = config.DATASET
    run = Run(dataset, args.dry_run, args.force)
    run.dataset_description()

    for sub in subjects(run.bids, args.subjects, dataset):
        for ses_path in sorted(glob.glob(os.path.join(run.bids, sub, "ses-*"))):
            ses = os.path.basename(ses_path)
            run.task_names(sub, ses)
            run.intended_for(sub, ses)
            run.check(sub, ses)

    counts = {}
    for kind, _ in run.log:
        counts[kind] = counts.get(kind, 0) + 1
    print("%s: %s%s" % (dataset, ", ".join("%s %d" % kv for kv in sorted(counts.items()))
                        or "nothing to do", "  (dry run)" if args.dry_run else ""))
    for kind, msg in run.log:
        if kind in (ERROR, WARN):
            print("  %-5s %s" % (kind, msg))
    sys.exit(1 if counts.get(ERROR) else 0)


if __name__ == "__main__":
    main()
