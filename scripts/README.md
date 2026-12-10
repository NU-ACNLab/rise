# RISE: DICOM → BIDS → fMRIPrep on Quest

Temple, one site, three timepoints: T1 → `ses-1`, T3 → `ses-2`, T5 → `ses-3`.
Per session: T1w, MID ×2, chatroom ×1, and two spin-echo fieldmap pairs.

## Pipeline

| step | script | where it runs |
|---|---|---|
| identify | `0_identify_dicoms.py` | login node (reads zip names + one header) |
| unzip + convert | `1_dic_to_nifti.sh` | compute node |
| rename | `2_nifti_to_bids_naming.py` | compute node |
| sort / deface | `3_deface.sh` | compute node |
| one session, 1→3 + 6 | `4_single_sub.sh SUB SES --src ZIP` | compute node |
| everything new | `5_wholedir.sh [SES]` | **login node**: submits a Slurm array |
| metadata + checks | `6_bids_metadata.py [SUB…]` | anywhere |
| BIDS tables | `7_bids_tables.py` | anywhere: participants / sessions / scans.tsv |
| fMRIPrep | `8_fmriprep.sh SES [SUB…]` | **login node**: submits a Slurm array |

Each study has its own copy of these scripts, in `studies/rise/scripts/` and
`studies/crest/scripts/`. The copies are identical apart from the study block
at the top of `config.py`, so each only ever touches its own study.

Day to day it's two commands, run from that study's scripts folder:

```bash
bash 5_wholedir.sh          # convert whatever is new
bash 8_fmriprep.sh ses-2    # preprocess every ses-2 subject not yet done
```

Logs (Slurm output, manifests, repeat picks, pydeface errors) go to the
study's `scripts/logs/`, and can be cleared any time.

Everything dataset-specific is in `config.py`. Everything Quest-specific
(account, modules, container, license) is in `quest_env.sh`.

## Setup (once)

1. Create the conversion environment. The commands are at the top of `quest_env.sh`.
2. Build the fMRIPrep image, on a compute node:
   ```bash
   srun -A p31589 -p short -t 2:00:00 --mem=16G --pty bash
   module load singularity/latest
   export SINGULARITY_TMPDIR=/scratch/$USER SINGULARITY_CACHEDIR=/scratch/$USER
   cd /projects/b1108/software/singularity_images
   singularity build fmriprep_25.2.8.sif docker://nipreps/fmriprep:25.2.8
   ```
3. Check the lines marked `CONFIRM` in `config.py` and `quest_env.sh`.
4. Make the scripts executable: `chmod +x *.sh *.sbatch`.
5. `bids/` should hold only `sourcedata/` (the session zips). Move any older
   converted data out first: a session that already has a T1w is skipped.

## Start to finish

From the study's scripts folder (`cd /projects/b1108/studies/rise/scripts`).

1. **Identify the zips** (login node is fine):
   ```bash
   source quest_env.sh
   python 0_identify_dicoms.py
   ```
   Every zip should have a participant, a session and a date. Fix anything
   flagged (`ID CONFLICT`, `SESSION CONFLICT`, `CONFLICT`, `WRONG DATASET`)
   by renaming the zip, or moving the one you don't want out of
   `sourcedata/`, and run it again. Flagged zips are not converted.

2. **Test one subject** on an interactive node:
   ```bash
   srun -A p31589 -p short -t 1:00:00 --mem=8G --pty bash
   bash 4_single_sub.sh 50231 ses-1 \
        --src /projects/b1108/studies/rise/data/raw/neuroimaging/bids/sourcedata/sub-50231_ses-1_dicoms.zip --dry-run
   ```
   Check that every series is matched (only scouts unmatched) and the bold
   volume counts match `EXPECTED_VOLUMES`. Then delete `bids/sub-50231/ses-1/`.

3. **Convert everything** (login node; submits a Slurm array):
   ```bash
   bash 5_wholedir.sh ses-1
   ```

4. **QC before fMRIPrep**, once the batch's finalize job is done:
   - `qc/deface/deface_contact_sheet_ses-1.png`: red only on the face.
   - `scripts/logs/repeats.tsv`: check against the scan notes; settle every
     `NEEDS VISUAL QC` T1w (see Repeated T1w below).
   - `scripts/logs/incomplete_runs.tsv`: runs left out as cut short.
   - The finalize log (`scripts/logs/finalize_<job>.log`): `6_` errors and
     any T1w not defaced.
   Rerun `bash 5_wholedir.sh ses-1` after any fixes.

5. **fMRIPrep, one subject first** (login node):
   ```bash
   bash 8_fmriprep.sh ses-1 50231
   ```
   Once its FreeSurfer has started (`fmriprep_25.2.8/ses-1/freesurfer/` holds
   `fsaverage`), submit the rest. Starting all at once can make jobs collide
   while copying `fsaverage` into the shared FreeSurfer folder.
   ```bash
   bash 8_fmriprep.sh ses-1
   ```
   Check the first subject's report: the ses-1 T1w was used and both
   fieldmap pairs were applied.

## Running one session step by step

Same steps the batch runs, one at a time. Use an interactive compute node,
not a login node, and run from this scripts folder:

```bash
srun -A p31589 -p short -t 2:00:00 --mem=8G --pty bash
cd /projects/b1108/studies/rise/scripts
source quest_env.sh

ZIP=/projects/b1108/studies/rise/data/raw/neuroimaging/bids/sourcedata/sub-50231_ses-3_dicoms.zip

python 0_identify_dicoms.py                          # 1. check ID + session read from the zip
bash   1_dic_to_nifti.sh 50231 ses-3 --src $ZIP      # 2. unzip + dcm2niix (raw names)
python 2_nifti_to_bids_naming.py 50231 ses-3 --dry-run   # 3a. preview the renaming
python 2_nifti_to_bids_naming.py 50231 ses-3         # 3b. rename
bash   3_deface.sh 50231 ses-3                       # 4. sort into anat/func/fmap, deface, QC image
python 6_bids_metadata.py 50231                      # 5. IntendedFor, TaskName, checks
python 7_bids_tables.py                              # 6. participants.tsv, sessions.tsv, scans.tsv
bash   8_fmriprep.sh ses-3 50231                     # 7. submit fMRIPrep (from a login node is fine)
```

Steps 2–5 are what `4_single_sub.sh` runs; step 6 is what the batch's final
job runs, once, after every session is converted. To start a session over,
delete `bids/sub-X/ses-N/` and its `qc/deface/status/` marker.

## How things are decided

**Input.** One zip per scan session in `bids/sourcedata/`, e.g.
`sub-50231_ses-3_dicoms.zip`, which unzips to `ALLOY-RISE-50231-T5/<n>/DICOM/`.

**Who and when.** `0_` reads the zips without unzipping. It takes the ID and
session from the zip name (`sub-50231_ses-3`), checks them against the folder
inside (`ALLOY-RISE-50231-T5`, where T5 → ses-3), and reads one DICOM header
for the scan date and study UID. If the names disagree, a zip names the other
dataset, or two different scans claim the same sub/ses, that zip is flagged
and not converted. Fix the zip name and rerun.

**Unzipping.** This is the first step of conversion. Each zip is unpacked into
a temporary folder in `/scratch/$USER`, converted, and the temporary copy is
deleted. The zip stays in `sourcedata/` as the archive. To keep the unzipped
folders, set `UNZIP_DIR` in `config.py`.

**Which fieldmap goes with which task.** Both pairs have the same series name.
Each fieldmap is given to the first bold series acquired after it, so 6/7 →
`acq-mid`, 12/14 → `acq-chatroom`. A fieldmap with no bold series after it
(e.g. chatroom not run) is given to no task: it goes to `unused/` and shows as
`WARN unmatched` in the session's Slurm log. `IntendedFor` is written to match.
`6_` checks that every pair has opposite polarity and that `dir-AP` is `j-`.

**Repeated scans.** Any series can have been rerun at the scanner. The
renamer keeps one and sets the others aside (moved to `unused/`, never
deleted):

| repeated | kept |
|---|---|
| bold run | latest run with the full volume count (MID 289, chatroom 390, set in `EXPECTED_VOLUMES`); if none is complete, none |
| SBRef | the one next to the bold that was kept |
| fieldmap | the latest one before its task |
| T1w | none until you choose one by eye (below) |

Every repeated scan, including T1w and scouts, is printed as a `REPEAT` line
and appended to `scripts/logs/repeats.tsv`. Check it against the scan notes.
To override a pick, add a row to `series_choices.tsv` in the dataset root
(tab-separated) and reconvert that session:

```
subject	session	target	keep_series
50231	ses-3	task-mid_run-01_bold	8
50231	ses-3	acq-chatroom_dir-AP_epi	11
50231	ses-3	acq-chatroom_dir-PA_epi	12
50231	ses-3	T1w	5
```

Override a fieldmap's AP and PA together, so both come from the same pair.

**Repeated T1w.** No T1w goes into `bids/` for that session, so fMRIPrep skips
it. The `repeats.tsv` row reads `NEEDS VISUAL QC`. The candidates are in
`unused/sub-X/ses-N/`: view them, add the series you want as a `T1w` row in
`series_choices.tsv`, delete `bids/sub-X/ses-N/`, and reconvert that session.
The chosen one is named `run-1_T1w`.

**Cut-short runs.** A bold run with fewer volumes than `EXPECTED_VOLUMES` (or
whose volume count cannot be read) is never renamed: it goes to `unused/` with
its SBRef, prints an `INCOMPLETE` line, and is listed in
`scripts/logs/incomplete_runs.tsv`. fMRIPrep never sees it. The rest of the
session is converted as usual.

**Defacing.** Every T1w is defaced with pydeface before anything else uses
it, and the defaced image replaces the original in `bids/`. The face is
still in the DICOM zip if it's ever needed.

- A QC image per T1w goes to `qc/deface/`: three sagittal slices with the
  removed voxels in red. After each batch, `qc/deface/deface_contact_sheet_ses-N.png`
  shows every subject in that session side by side. Red should stay on the
  face. Red reaching the frontal pole or orbitofrontal cortex means pydeface
  cut into brain (usually a tilted head), and that subject needs redoing.
- If pydeface fails, the session's Slurm task fails, the error is in
  `scripts/logs/deface/<T1w>.log`, and the end-of-batch summary lists it. The next
  `5_wholedir.sh` retries the defacing only, without reconverting.
- `8_fmriprep.sh` skips any session whose T1w hasn't been defaced, so
  fMRIPrep never runs on an image that is replaced afterwards.
- Success is recorded as `qc/deface/status/<T1w>.ok`. Delete the marker and the
  QC image to force a session to be defaced again (after reconverting it).

**Nothing is deleted.** Scouts and any series no rule matched go to `unused/`.

## fMRIPrep notes

- Each session is run separately into `fmriprep/ses-N/`, with
  `--session-label N --subject-anatomical-reference sessionwise`, so each
  session is processed on its own T1w. Without that, fMRIPrep would build one
  anatomical across T1/T3/T5.
- The image is `fmriprep_25.2.8.sif` (build command in `quest_env.sh`).
  Don't change versions mid-study.
- FreeSurfer subject folders include the session, e.g. `sub-50231_ses-1`.
- Jobs now ask for 8 CPUs. The old scripts got 1.
- Output: `data/preprocessed/neuroimaging/fmriprep_<version>/ses-N/`, with the
  version read from the container. FreeSurfer goes in
  `fmriprep_<version>/ses-N/freesurfer/sub-X_ses-N/`.
- Each subject gets its own work dir, which is deleted on success. You no
  longer need `rm_work.sh`.
- A subject counts as done when `fmriprep/ses-N/sub-X.html` exists.
