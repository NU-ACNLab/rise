import glob
import io
import os
import re
import sys
import zipfile

import pydicom

import config

# Work out the participant and session of every scan-session zip.
#
# Usage: python 0_identify_dicoms.py [--tsv PATH]
#
#   python 0_identify_dicoms.py                  # print the table
#   python 0_identify_dicoms.py --tsv m.tsv      # also write it (5_ uses this)
#
# Reads bids/sourcedata/*.zip without unzipping: the ID (RISE 5####, CREST
# 1#####) and timepoint (T1/T3/T5) come from the zip name and the folder
# inside it (ALLOY-RISE-50231-T5 -> 50231, ses-3), cross-checked against one
# DICOM header read straight out of the zip. Already-unzipped session folders
# in the same place are handled the same way.
#
# If the sources disagree, or a zip has no ID or timepoint, it is flagged and
# 5_wholedir.sh skips it -- rename the zip (e.g. sub-50231_ses-3_dicoms.zip) and
# it is picked up on the next run.

FIELDS = ("PatientID", "PatientName", "StudyDescription")

TIMEPOINT_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])T([135])(?![0-9])", re.IGNORECASE),   # T1, _T3, -t5
)
SES_PATTERN = re.compile(r"(?<![A-Za-z0-9])ses-?0*([123])(?![0-9])", re.IGNORECASE)

# 5_wholedir.sh reads this with IFS=tab, and bash collapses consecutive tabs,
# so an empty field would shift every column after it. Never write one.
TSV_COLUMNS = ["folder", "participant", "session", "study_date", "study_time", "n_files",
               "patient_id", "patient_name", "study_description", "study_uid",
               "flags"]
EMPTY = "-"

SKIP_EXTS = (".xml", ".txt", ".json", ".csv", ".log")


def candidate(name):
    base = os.path.basename(name.rstrip("/"))
    return bool(base) and not base.startswith(".") and not base.lower().endswith(SKIP_EXTS)


def first_valid(readers):
    """First header that carries a StudyInstanceUID. Catalog .xml files and
    the PhoenixZIPReport have no study info, so keep trying (up to 200)."""
    for tried, read in enumerate(readers):
        if tried >= 200:
            break
        try:
            ds = pydicom.dcmread(read(), stop_before_pixels=True, force=True)
        except Exception:
            continue
        if getattr(ds, "StudyInstanceUID", None):
            return ds
    return None


def inspect_zip(path):
    """(header, n_files, top-level folder names) without extracting."""
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        return None, 0, []
    with zf:
        files = sorted(n for n in zf.namelist() if not n.endswith("/"))
        tops = sorted({n.split("/", 1)[0] for n in files if "/" in n})
        readers = (lambda n=n: io.BytesIO(zf.read(n)) for n in files if candidate(n))
        return first_valid(readers), len(files), tops


def inspect_dir(path):
    files = sorted(p for p in glob.iglob(os.path.join(glob.escape(path), "**", "*"),
                                         recursive=True) if os.path.isfile(p))
    readers = (lambda p=p: p for p in files if candidate(p))
    return first_valid(readers), len(files), []


def tag(ds, name):
    value = getattr(ds, name, None)
    return "" if value is None else str(value).strip()


def find_all(pattern, sources):
    """{value: [source names]} for every match of pattern across sources."""
    found = {}
    for label, text in sources:
        for m in pattern.finditer(text):
            found.setdefault(m.group(1), []).append(label)
    return found


def identify(dataset, source, tops, ds, flags):
    sources = ([("name", source)] + [("inner folder", t) for t in tops]
               + [(f, tag(ds, f)) for f in FIELDS])

    # participant
    ids = find_all(re.compile(config.ID_REGEX), sources)
    participant = None
    if len(ids) == 1:
        participant = next(iter(ids))
    elif len(ids) > 1:
        flags.append("ID CONFLICT: %s" % " / ".join(
            "%s in %s" % (v, ",".join(s)) for v, s in sorted(ids.items())))
    else:
        flags.append("NO ID: no %s ID in zip name, inner folder or headers" % dataset)

    # The other dataset's name or ID format means the zip is in the wrong place.
    for other, spec in config.OTHER_STUDIES.items():
        named = find_all(re.compile(r"(?<![A-Za-z])(%s)(?![A-Za-z])" % other, re.I), sources)
        if named or (find_all(re.compile(spec), sources) and not ids):
            flags.append("WRONG DATASET: looks like a %s scan" % other)

    # session
    sessions = {}
    for pattern in TIMEPOINT_PATTERNS:
        for value, where in find_all(pattern, sources).items():
            sessions.setdefault(config.SESSIONS["T" + value], []).extend(where)
    for value, where in find_all(SES_PATTERN, sources).items():
        sessions.setdefault("ses-" + value, []).extend(where)

    session = None
    if len(sessions) == 1:
        session = next(iter(sessions))
    elif len(sessions) > 1:
        flags.append("SESSION CONFLICT: %s" % " / ".join(
            "%s in %s" % (v, ",".join(s)) for v, s in sorted(sessions.items())))
    else:
        flags.append("NO TIMEPOINT: no ses-N or T1/T3/T5 in zip name or inner folder")

    return participant, session


def scan_source(dataset, path):
    """One row for a session zip (or unzipped session folder)."""
    name = os.path.basename(path)
    label = name[:-4] if name.lower().endswith(".zip") else name
    flags = []
    row = dict.fromkeys(TSV_COLUMNS, "?")
    row["folder"] = name

    ds, n_files, tops = inspect_zip(path) if os.path.isfile(path) else inspect_dir(path)
    row["n_files"] = n_files
    if ds is None:
        row["flags"] = "UNREADABLE: no DICOM with a StudyInstanceUID found"
        return row

    for col, name in (("patient_id", "PatientID"), ("patient_name", "PatientName"),
                      ("study_description", "StudyDescription"),
                      ("study_date", "StudyDate"), ("study_time", "StudyTime"),
                      ("study_uid", "StudyInstanceUID")):
        row[col] = tag(ds, name) or EMPTY

    participant, session = identify(dataset, label, tops, ds, flags)
    row["participant"] = participant or "?"
    row["session"] = session or "?"
    row["flags"] = "; ".join(flags) or EMPTY
    return row


def flag_clashes(rows):
    """Same study in two folders is a duplicate (5_ converts the first only).
    Two different studies claiming the same sub/ses is a conflict -- neither
    is converted until someone decides which is right."""
    def add(row, note):
        row["flags"] = note if row["flags"] in (EMPTY, "?") else row["flags"] + "; " + note

    by_uid, by_key = {}, {}
    for row in rows:
        if row["study_uid"] not in ("?", EMPTY):
            by_uid.setdefault(row["study_uid"], []).append(row)
        if "?" not in (row["participant"], row["session"]):
            by_key.setdefault((row["participant"], row["session"]), []).append(row)

    for group in by_uid.values():
        if len(group) > 1:
            for row in group:
                add(row, "DUPLICATE STUDY: same scan as %s" % ", ".join(
                    r["folder"] for r in group if r is not row))

    for (sub, ses), group in by_key.items():
        if len({r["study_uid"] for r in group}) > 1:
            for row in group:
                add(row, "CONFLICT: %d different scans claim sub-%s %s (%s)" % (
                    len(group), sub, ses, ", ".join(r["folder"] for r in group)))


def write_tsv(path, columns, rows):
    with open(path, "w") as fh:
        fh.write("\t".join(columns) + "\n")
        for r in rows:
            fh.write("\t".join(str(r.get(c, "n/a")) for c in columns) + "\n")


def scan_all():
    """One row per session zip (or unzipped session folder) in the DICOM
    folder, with duplicates and clashes flagged. Also used by 7_bids_tables.py
    for the scan dates."""
    dicom_root = config.dicom_dir()
    if not os.path.isdir(dicom_root):
        sys.exit("no such directory: %s" % dicom_root)

    # Zips, plus any already-unzipped session folder that has no zip beside it.
    entries = sorted(e for e in os.listdir(dicom_root) if not e.startswith("."))
    zips = {e[:-4] for e in entries if e.lower().endswith(".zip")}
    sources = [os.path.join(dicom_root, e) for e in entries
               if (e.lower().endswith(".zip") and os.path.isfile(os.path.join(dicom_root, e)))
               or (os.path.isdir(os.path.join(dicom_root, e)) and e not in zips)]
    if not sources:
        sys.exit("no session zips or folders in %s" % dicom_root)
    rows = [scan_source(config.DATASET, p) for p in sources]
    flag_clashes(rows)
    return rows


def main():
    argv = sys.argv[1:]
    tsv_path = None
    if "--tsv" in argv:
        i = argv.index("--tsv")
        if i + 1 >= len(argv):
            sys.exit("--tsv needs a path")
        tsv_path = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    if argv:
        sys.exit("usage: %s [--tsv PATH]" % os.path.basename(sys.argv[0]))

    rows = scan_all()

    width = max([len(r["folder"]) for r in rows] + [6])
    print("%-*s  %-10s  %-6s  %-8s  %6s" % (width, "SOURCE", "PARTICIPANT", "SES",
                                             "DATE", "FILES"))
    for r in rows:
        print("%-*s  %-10s  %-6s  %-8s  %6s" % (width, r["folder"], r["participant"],
                                                 r["session"], r["study_date"], r["n_files"]))
        if r["flags"] not in (EMPTY, "?"):
            for note in r["flags"].split("; "):
                print("%s  ^ %s" % (" " * width, note))

    bad = [r for r in rows if "?" in (r["participant"], r["session"])]
    print("\n%d session(s), %d not identified" % (len(rows), len(bad)))

    if tsv_path:
        write_tsv(tsv_path, TSV_COLUMNS, rows)


if __name__ == "__main__":
    main()
