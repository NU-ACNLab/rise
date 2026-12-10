#!/bin/bash
# Quest settings and software, sourced by every shell script.
#
# One-time setup (login node is fine):
#
#   module load mamba
#   mamba create -p /projects/b1108/software/envs/temple_bids -c conda-forge \
#         python=3.11 dcm2niix pydicom nibabel matplotlib
#   mamba activate /projects/b1108/software/envs/temple_bids
#   pip install pydeface
#
# pydeface calls FSL's flirt. `module spider fsl` shows the exact module name;
# put it in FSL_MODULE. Then check with:
#   source quest_env.sh && which dcm2niix pydeface flirt && python -c "import pydicom"

# ---- Slurm --------------------------------------------------------------
QUEST_ACCOUNT=${QUEST_ACCOUNT:-p31589}
QUEST_PARTITION=${QUEST_PARTITION:-short}          # conversion: <4 h per session
FMRIPREP_PARTITION=${FMRIPREP_PARTITION:-normal}   # fMRIPrep: up to 48 h
MAIL_USER=${MAIL_USER:-ninakougan@northwestern.edu}

# ---- conversion software ------------------------------------------------
TEMPLE_ENV=${TEMPLE_ENV:-/projects/b1108/software/envs/temple_bids}
FSL_MODULE=${FSL_MODULE:-fsl/6.0.7.8}                      # CONFIRM with: module spider fsl

# ---- fMRIPrep -----------------------------------------------------------
# fMRIPrep 25.2.8 (LTS series). Build once, on a compute node:
#   singularity build fmriprep_25.2.8.sif docker://nipreps/fmriprep:25.2.8
# Don't change the version partway through a study -- sessions would differ
# by software.
FMRIPREP_SIF=${FMRIPREP_SIF:-/projects/b1108/software/singularity_images/fmriprep_25.2.8.sif}
FS_LICENSE=${FS_LICENSE:-/projects/b1108/software/freesurfer_license/license.txt}

export QUEST_ACCOUNT QUEST_PARTITION FMRIPREP_PARTITION MAIL_USER FMRIPREP_SIF FS_LICENSE

if [ -z "$TEMPLE_ENV_LOADED" ]; then
    if command -v module >/dev/null 2>&1; then
        module load "$FSL_MODULE" >/dev/null 2>&1 || echo "quest_env: could not load $FSL_MODULE (pydeface will fail)" >&2
        module load mamba >/dev/null 2>&1
    fi
    if [ -d "$TEMPLE_ENV" ] && command -v conda >/dev/null 2>&1; then
        eval "$(conda shell.bash hook 2>/dev/null)"
        conda activate "$TEMPLE_ENV"
    fi
    export TEMPLE_ENV_LOADED=1
fi
