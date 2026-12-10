import glob
import os
import sys

import matplotlib
matplotlib.use("Agg")                 # no display on Quest compute nodes
import matplotlib.pyplot as plt       # noqa: E402
import nibabel as nib                 # noqa: E402
import numpy as np                    # noqa: E402

# Visual check that defacing removed the face and nothing else.
#
#   python deface_qc.py ORIGINAL DEFACED OUT.png     # one T1w (3_deface.sh calls this)
#   python deface_qc.py --sheet QC_DIR SES OUT.png   # contact sheet for a session
#
# The single-subject image shows three sagittal slices of the defaced T1w with
# the removed voxels in red. What to look for: red confined to the face, nose
# and chin. Red touching the frontal pole or orbitofrontal cortex -- usually
# from a tilted head -- means pydeface cut into brain, and that subject needs
# redoing (reconvert and deface by hand, or leave undefaced for preprocessing).
#
# A thumbnail of the middle slice goes to <OUT dir>/thumbs/ for the contact
# sheet, which puts every subject in a session side by side.

DPI = 90


def canonical(path):
    """Data in RAS orientation, so axis 0 is left-right whatever the
    acquisition (the T1w is acquired sagittally)."""
    img = nib.as_closest_canonical(nib.load(path))
    return np.asarray(img.get_fdata(), dtype=np.float32), img.header.get_zooms()[:3]


def panels(original, defaced):
    orig, zooms = canonical(original)
    face, _ = canonical(defaced)
    if orig.shape != face.shape:
        raise ValueError("original %s and defaced %s differ in shape" % (orig.shape, face.shape))

    thr = 0.05 * np.percentile(orig, 99)
    removed = (orig > thr) & (face == 0)

    # Sagittal slices at the midline and +/- 20 mm, within the head's extent.
    head_x = np.nonzero((orig > thr).any(axis=(1, 2)))[0]
    mid = int(round((head_x[0] + head_x[-1]) / 2)) if head_x.size else orig.shape[0] // 2
    step = int(round(20.0 / zooms[0]))
    xs = [max(0, min(orig.shape[0] - 1, mid + d)) for d in (-step, 0, step)]

    vmax = float(np.percentile(face[face > 0], 99.5)) if (face > 0).any() else 1.0
    aspect = zooms[2] / zooms[1]
    return [(np.rot90(face[x]), np.rot90(removed[x]), x) for x in xs], vmax, aspect, int(removed.sum())


def draw(ax, img, mask, vmax, aspect):
    ax.imshow(img, cmap="gray", vmin=0, vmax=vmax, aspect=aspect)
    overlay = np.zeros(mask.shape + (4,), dtype=np.float32)
    overlay[mask] = (1.0, 0.1, 0.1, 0.55)
    ax.imshow(overlay, aspect=aspect)
    ax.set_axis_off()


def single(original, defaced, out_png):
    views, vmax, aspect, n_removed = panels(original, defaced)
    name = os.path.basename(defaced if "_defaced" not in defaced else original)
    name = name.replace(".nii.gz", "")

    fig, axes = plt.subplots(1, 3, figsize=(12, 4.6), facecolor="k")
    for ax, (img, mask, x), label in zip(axes, views, ("left 20 mm", "midline", "right 20 mm")):
        draw(ax, img, mask, vmax, aspect)
        ax.set_title("%s (x=%d)" % (label, x), color="w", fontsize=9)
    fig.suptitle("%s -- removed voxels in red (%d)" % (name, n_removed), color="w", fontsize=11)
    fig.tight_layout()
    os.makedirs(os.path.dirname(out_png) or ".", exist_ok=True)
    fig.savefig(out_png, dpi=DPI, facecolor="k")
    plt.close(fig)

    thumbs = os.path.join(os.path.dirname(out_png) or ".", "thumbs")
    os.makedirs(thumbs, exist_ok=True)
    img, mask, _ = views[1]
    fig, ax = plt.subplots(figsize=(3, 3.4), facecolor="k")
    draw(ax, img, mask, vmax, aspect)
    ax.set_title(name.split("_run-")[0], color="w", fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(thumbs, os.path.basename(out_png)), dpi=DPI, facecolor="k")
    plt.close(fig)
    print("  deface QC -> %s" % out_png)


def sheet(qc_dir, ses, out_png):
    tiles = sorted(glob.glob(os.path.join(qc_dir, "thumbs", "*_%s_*T1w.png" % ses)))
    if not tiles:
        print("  no deface thumbnails for %s" % ses)
        return
    cols = min(8, len(tiles))
    rows = (len(tiles) + cols - 1) // cols
    fig, axes = plt.subplots(rows, cols, figsize=(2.2 * cols, 2.5 * rows),
                             facecolor="k", squeeze=False)
    for ax in axes.ravel():
        ax.set_axis_off()
    for ax, path in zip(axes.ravel(), tiles):
        ax.imshow(plt.imread(path))
    fig.suptitle("Defacing, %s -- red should stay on the face (%d T1w)" % (ses, len(tiles)),
                 color="w", fontsize=12)
    fig.tight_layout()
    fig.savefig(out_png, dpi=DPI, facecolor="k")
    plt.close(fig)
    print("  deface contact sheet (%d) -> %s" % (len(tiles), out_png))


def main():
    args = sys.argv[1:]
    if args[:1] == ["--sheet"] and len(args) == 4:
        sheet(*args[1:])
    elif len(args) == 3:
        single(*args)
    else:
        sys.exit("usage: deface_qc.py ORIGINAL DEFACED OUT.png | --sheet QC_DIR SES OUT.png")


if __name__ == "__main__":
    main()
