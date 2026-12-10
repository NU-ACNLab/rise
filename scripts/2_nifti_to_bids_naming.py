import fnmatch
import glob
import os
import re
import sys

import config

# Rename raw dcm2niix output to BIDS names.
#
# Usage: python 2_nifti_to_bids_naming.py SUB SES [--dry-run]
#
#   python 2_nifti_to_bids_naming.py 50123 ses-1 --dry-run
#
# Rules live in config.SERIES. This file applies them, picks one series when a
# scan was repeated at the scanner (see choose()), and reports what is missing
# or unmatched. Repeats not kept stay unrenamed; 3_deface.sh moves them to
# unused/, and every pick is appended to the study's scripts/logs/repeats.tsv.
# A bold run short of config.EXPECTED_VOLUMES is set aside the same way, with
# its SBRef, and listed in scripts/logs/incomplete_runs.tsv. A repeated T1w
# keeps none until one is chosen in series_choices.tsv (target T1w).

KNOWN_EXTS = (".nii.gz", ".nii", ".json", ".bval", ".bvec")
SERIES_NO = re.compile(r"--s(\d+)--")


def get_ext(path):
    """'nii.gz', 'json', ... -- independent of how many dots PatientName has."""
    base = os.path.basename(path)
    for ext in KNOWN_EXTS:
        if base.endswith(ext):
            return ext[1:]
    return base.split(".", 1)[1] if "." in base else ""


def stem(path):
    return os.path.basename(path)[: -(len(get_ext(path)) + 1)]


def series_number(path):
    m = SERIES_NO.search(os.path.basename(path))
    return int(m.group(1)) if m else None


def matches(directory, pattern):
    return sorted(glob.glob(os.path.join(glob.escape(directory), pattern)))


def raw_files(directory):
    """dcm2niix output not yet renamed -- the '--' only exists before renaming."""
    return sorted(p for p in glob.glob(os.path.join(glob.escape(directory), "*--*"))
                  if os.path.isfile(p))


def bold_series(directory):
    """{series number: task} for every bold series present, from the rules."""
    out = {}
    for kind, pattern, suffix in config.SERIES:
        if kind == "one" and suffix.endswith("_bold"):
            task = re.search(r"task-([^_]+)", suffix).group(1)
            for path in matches(directory, pattern):
                n = series_number(path)
                if n is not None:
                    out[n] = task
    return out


def fmap_task(n, bolds):
    """Task of the first bold acquired after series n. None if no bold follows
    it: that fieldmap is given to no task and goes to unused/."""
    if n is None:
        return None
    after = [s for s in bolds if s > n]
    return bolds[min(after)] if after else None


def n_volumes(files):
    """Volume count of the series' NIfTI, or None if it can't be read."""
    nii = [f for f in files if f.endswith((".nii.gz", ".nii"))]
    if not nii:
        return None
    try:
        import nibabel
        shape = nibabel.load(nii[0]).shape
    except Exception:
        return None
    return shape[3] if len(shape) > 3 else 1


def read_choices():
    """series_choices.tsv: subject, session, target, keep_series.

    Overrides the automatic pick for a repeated scan, e.g. when the scan notes
    say the earlier run is the good one:
        subject  session  target                keep_series
        50231    ses-3    task-mid_run-01_bold  8
    """
    path = os.path.join(config.root(), "series_choices.tsv")
    choices = {}
    if not os.path.exists(path):
        return choices
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            try:
                key = (row["subject"].replace("sub-", ""), row["session"], row["target"])
                choices[key] = int(row["keep_series"])
            except (KeyError, ValueError):
                continue
    return choices


def plan(directory):
    """Group raw files by BIDS target and series.

    Returns ({target: {series: [files]}}, {series: [files]} for T1w).
    """
    bolds = bold_series(directory)
    claimed, targets, t1w = set(), {}, {}
    for kind, pattern, suffix in config.SERIES:
        files = [f for f in matches(directory, pattern) if f not in claimed]
        claimed.update(files)
        for path in files:
            n = series_number(path)
            if kind == "t1w":
                t1w.setdefault(n, []).append(path)
                continue
            if kind == "fmap":
                task = fmap_task(n, bolds)
                if task is None:
                    continue        # no bold after it: left unrenamed, reported as unmatched
                target = "%s-%s_%s" % (config.FMAP_ENTITY, task, suffix)
            elif kind == "one":
                target = suffix
            else:
                raise ValueError("unknown rule kind: %s" % kind)
            targets.setdefault(target, {}).setdefault(n, []).append(path)
    return targets, t1w


def choose(target, cands, override, kept):
    """Pick one series for a target that was acquired more than once.

    Returns (series, reason). Bold: the latest with the full volume count
    (an aborted run is short); if none is complete, the longest. SBRef: the
    one nearest the bold that was kept. Everything else (fieldmaps): the
    latest, i.e. the one acquired closest before its task.
    """
    if override is not None:
        if override in cands:
            return override, "chosen in series_choices.tsv"
        print("  WARN series_choices.tsv asks for s%s for %s, which is not present"
              % (override, target))
    if len(cands) == 1:
        return next(iter(cands)), None

    if target.endswith("_bold"):
        task = re.search(r"task-([^_]+)", target).group(1)
        need = config.EXPECTED_VOLUMES.get(task)
        vols = {n: n_volumes(files) for n, files in cands.items()}
        detail = ", ".join("s%s=%s vols" % (n, vols[n] if vols[n] is not None else "?")
                           for n in sorted(cands))
        if need and all(v is not None for v in vols.values()):
            complete = [n for n in cands if vols[n] >= need]
            if complete:
                return max(complete), "latest complete run, %d vols expected (%s)" % (need, detail)
            best = max(cands, key=lambda n: (vols[n], n))
            return best, "NONE COMPLETE -- kept the longest, %d vols expected (%s)" % (need, detail)
        return max(cands), "latest; volume count unavailable, check by hand (%s)" % detail

    if target.endswith("_sbref"):
        bold = kept.get(target[: -len("_sbref")] + "_bold")
        if bold is not None:
            return min(cands, key=lambda n: (abs(n - bold), -n)), "nearest the kept bold s%d" % bold

    return max(cands), "latest acquisition"


class Renamer:
    def __init__(self, directory, sub, ses, dry_run):
        self.directory, self.sub, self.ses = directory, sub, ses
        self.dry_run = dry_run
        self.planned = set()       # targets claimed this run -- catches dry-run collisions
        self.done = set()          # sources renamed
        self.set_aside = set()     # repeats not kept -- 3_deface.sh moves them to unused/
        self.repeats = []          # (target, kept, [set aside], reason)
        self.incomplete = []       # (target, series, volumes, expected, why)

    def target(self, suffix, path):
        return os.path.join(self.directory, "sub-%s_%s_%s.%s"
                            % (self.sub, self.ses, suffix, get_ext(path)))

    def rename(self, old, new):
        # Last line of defence: never let one file overwrite another.
        if new in self.planned or (os.path.exists(new)
                                   and os.path.abspath(old) != os.path.abspath(new)):
            raise SystemExit(
                "COLLISION: %s maps to %s, which is already taken.\n"
                "Two files of one series match the same rule -- narrow the glob "
                "in config.SERIES." % (os.path.basename(old), os.path.basename(new)))
        self.planned.add(new)
        self.done.add(old)
        print("  %s -> %s" % (os.path.basename(old), os.path.basename(new)))
        if not self.dry_run:
            os.rename(old, new)

    def run(self, choices):
        targets, t1w = plan(self.directory)

        # T1w: one per session. With a repeat, none goes into BIDS until one is
        # chosen by eye: add a row to series_choices.tsv (target T1w) and
        # reconvert. Until then the session has no T1w, so fMRIPrep skips it.
        t1w_order = sorted(t1w, key=lambda n: n or 0)
        if len(t1w_order) == 1:
            for path in sorted(t1w[t1w_order[0]]):
                self.rename(path, self.target("run-1_T1w", path))
        elif t1w_order:
            pick = choices.get((self.sub, self.ses, "T1w"))
            if pick in t1w:
                for path in sorted(t1w[pick]):
                    self.rename(path, self.target("run-1_T1w", path))
                others = [n for n in t1w_order if n != pick]
                reason = "chosen in series_choices.tsv"
            else:
                if pick is not None:
                    print("  WARN series_choices.tsv asks for s%s for T1w, which is not present" % pick)
                others, pick = t1w_order, ""
                reason = ("NEEDS VISUAL QC -- no T1w kept; pick one, add it to "
                          "series_choices.tsv (target T1w), reconvert")
            for m in others:
                self.set_aside.update(t1w[m])
            self.repeats.append(("T1w", pick, others, reason))
            print("  REPEAT T1w: kept %s, set aside %s -- %s"
                  % ("s%s" % pick if pick != "" else "none",
                     ", ".join("s%s" % m for m in others), reason))

        # Bold first, so an SBRef can follow the bold that was kept.
        kept = {}
        order = sorted(targets, key=lambda t: (not t.endswith("_bold"), t))
        for target in order:
            cands = targets[target]
            override = choices.get((self.sub, self.ses, target))
            n, reason = choose(target, cands, override, kept)
            others = sorted(m for m in cands if m != n)

            # A bold run short of its full volume count (or one whose count
            # cannot be read) is cut short: it is set aside, never renamed,
            # so it never reaches fMRIPrep. Its SBRef follows it.
            if target.endswith("_bold"):
                task = re.search(r"task-([^_]+)", target).group(1)
                need = config.EXPECTED_VOLUMES.get(task)
                vols = n_volumes(cands[n])
                if need and (vols is None or vols < need):
                    why = ("volume count unreadable" if vols is None
                           else "%d of %d volumes" % (vols, need))
                    self.incomplete.append((target, n, vols if vols is not None else "?",
                                            need, why))
                    print("  INCOMPLETE %s: s%s, %s -- set aside, not in BIDS"
                          % (target, n, why))
                    others, n = sorted(cands), None
            elif target.endswith("_sbref"):
                bold = target[: -len("_sbref")] + "_bold"
                if bold in kept and kept[bold] is None:
                    for m in cands:
                        self.set_aside.update(cands[m])
                    kept[target] = None
                    continue

            kept[target] = n
            if n is not None:
                for path in sorted(cands[n]):
                    self.rename(path, self.target(target, path))
            for m in others:
                self.set_aside.update(cands[m])
            if len(cands) > 1:
                shown = [m for m in others if m != n]
                self.repeats.append((target, n if n is not None else "", shown, reason))
                print("  REPEAT %s: kept %s, set aside %s -- %s"
                      % (target, "s%s" % n if n is not None else "none",
                         ", ".join("s%s" % m for m in shown), reason))

        # Repeated series that no rule converts (e.g. the AAHead_Scout), so the
        # list covers every repeat. All of them go to unused/.
        ignored = {}
        for path in raw_files(self.directory):
            if path in self.done or path in self.set_aside:
                continue
            m = re.match(r".*?--(.+)--s(\d+)--", os.path.basename(path))
            if m:
                ignored.setdefault(m.group(1), set()).add(int(m.group(2)))
        for name, numbers in sorted(ignored.items()):
            if len(numbers) > 1:
                numbers = sorted(numbers)
                reason = "series not converted to BIDS; all moved to unused/"
                self.repeats.append((name, "", numbers, reason))
                print("  REPEAT %s: %s -- %s"
                      % (name, ", ".join("s%s" % m for m in numbers), reason))

    def log_incomplete(self):
        """logs/incomplete_runs.tsv: every bold run set aside as cut short."""
        if not self.incomplete or self.dry_run:
            return
        path = os.path.join(config.logs_dir(), "incomplete_runs.tsv")
        new = not os.path.exists(path)
        with open(path, "a") as fh:
            if new:
                fh.write("subject\tsession\ttarget\tseries\tvolumes\texpected\treason\n")
            for target, n, vols, need, why in self.incomplete:
                fh.write("%s\t%s\t%s\t%s\t%s\t%s\t%s\n" % (
                    self.sub, self.ses, target, n, vols, need, why))

    def log_repeats(self):
        if not self.repeats or self.dry_run:
            return
        path = os.path.join(config.logs_dir(), "repeats.tsv")
        new = not os.path.exists(path)
        with open(path, "a") as fh:
            if new:
                fh.write("subject\tsession\ttarget\tkept_series\tset_aside\treason\n")
            for target, n, others, reason in self.repeats:
                fh.write("%s\t%s\t%s\t%s\t%s\t%s\n" % (
                    self.sub, self.ses, target, n, ",".join(str(m) for m in others), reason))


def report(directory, sub, ses, renamer):
    """Missing expected outputs, and raw files no rule claimed."""
    present = {os.path.basename(p) for p in glob.glob(os.path.join(glob.escape(directory), "*"))}
    present |= {os.path.basename(p) for p in renamer.planned}
    prefix = "sub-%s_%s_" % (sub, ses)

    missing = []
    for suffix in config.EXPECTED:
        if suffix == "T1w":
            ok = any(re.match(re.escape(prefix) + r"(run-\d+_)?T1w\.nii\.gz$", n)
                     for n in present)
        else:
            ok = (prefix + suffix + ".nii.gz") in present
        if not ok:
            missing.append(suffix)

    leftover = [p for p in raw_files(directory)
                if p not in renamer.done and p not in renamer.set_aside
                and not any(fnmatch.fnmatch(os.path.basename(p), g)
                            for g in config.IGNORED)]

    for suffix in missing:
        print("  WARN missing %s" % suffix)
    for path in leftover:
        print("  WARN unmatched %s (will be moved to unused/)" % os.path.basename(path))
    return missing, leftover


def main():
    args = [a for a in sys.argv[1:] if a != "--dry-run"]
    dry_run = "--dry-run" in sys.argv
    if len(args) != 2:
        sys.exit("usage: %s SUB SES [--dry-run]" % os.path.basename(sys.argv[0]))

    dataset = config.DATASET
    sub, ses = config.check_sub(args[0]), config.check_session(args[1])

    directory = os.path.join(config.bids_dir(), "sub-" + sub, ses)
    if not os.path.isdir(directory):
        sys.exit("no such session: %s" % directory)
    for sub_dir in ("anat", "func", "fmap"):
        os.makedirs(os.path.join(directory, sub_dir), exist_ok=True)

    print("renaming %s sub-%s %s%s" % (dataset, sub, ses, "  (dry run)" if dry_run else ""))
    renamer = Renamer(directory, sub, ses, dry_run)
    renamer.run(read_choices())
    renamer.log_repeats()
    renamer.log_incomplete()
    report(directory, sub, ses, renamer)


if __name__ == "__main__":
    main()
