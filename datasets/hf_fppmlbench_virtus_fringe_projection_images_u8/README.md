# FPP-ML-Bench: simulated fringe-projection camera frames (uint8)

This recipe collects the camera images of a structured-light 3D scanner,
known as fringe-projection profilometry (FPP). A projector shines fringe
patterns onto an object and a camera records them, deformed by the surface
shape. Phase-shifting analysis then turns those images into depth.
FPP-ML-Bench renders these images with **VIRTUS-FPP**, a physics-based
virtual FPP system in NVIDIA Isaac Sim that uses OptiX ray tracing. The
scanner has a 960x960 grayscale camera and a projector offset 0.1 m below and
0.125 m left of the camera. It scans 50 matte household and industrial
objects (YCB and NVIDIA Physical AI Warehouse assets) at 1.5-2.1 m, from 6
viewpoints rotated 60° apart.

**These are simulated sensor images, not photographs from a physical
camera.** Synthetic PIV particle images and Procgen frames are accepted
precedents for simulated material.

- Source: Hugging Face `aharoon/fpp-ml-bench`, pinned revision
  `4b4a095c2e8018a19dced96d5f8991c1b10ce874` (lastModified 2026-02-03). This is
  the authors' repository, not the `mengmengqqq/fpp-ml-bench` mirror.
- License: MIT. The dataset card front matter reads `license: mit`, the HF API
  gives `cardData.license = mit` and the tag `license:mit`, and the repository
  is ungated. The companion code repository `AnushLak/fpp-ml-bench` is also
  MIT. `download.sh` re-fetches the pinned card and checks its hash and the
  licence line. The card names no copyright holder, so attribution goes
  through the citations.
- Citation: Lakshman S, Haroon, Li, arXiv:2601.08900 (2026). Haroon et al.,
  *VIRTUS-FPP*, arXiv:2509.22685 (2025).

## What is emitted

One series, `fringe_image_u8` (primary, `native_numeric`).

Every viewpoint directory `fpp_synthetic_dataset/<object>/<A0..A300>/` holds
the 52-frame sequence `A_0.png` … `A_51.png`, each 960x960 8-bit grayscale.
The recipe takes the same three frames from every viewpoint, chosen by
position:

| frame | what it shows (probed) | PNG bytes over the 300 viewpoints |
|-------|------------------------|-----------------------------------|
| `A_0`  | low-frequency sinusoidal fringe; the card's documented single-shot model input | 42,883,288 |
| `A_25` | first frame of the high-frequency phase-shift block A_25..A_42 (~45 periods across) | 168,054,538 |
| `A_43` | first frame of the binary-stripe block A_43..A_51 | 71,816,582 |

- Each frame becomes one sample: 960 rows x 960 columns of raw uint8, top row
  first, 921,600 bytes.
- Expected output: 900 samples (50 objects x 6 viewpoints x 3 frames),
  829,440,000 bytes. The download is 282,769,220 bytes (900 PNGs, 282,754,408 bytes, plus the 14,812-byte card).
- Sample names follow `<object>__<viewpoint>__A_<k>.bin`. The index also
  records `object`, `viewpoint`, `frame_index`, the source path and SHA-256,
  the sample SHA-256, and min/max/mean/distinct/mode statistics.
- The values are stored unchanged: no rescaling, cropping or background
  removal.

All three frames come from the same renderer, camera, scene and exposure
chain. Only the projected pattern changes. They share one unit (camera DN,
0-255) and one value range: probed frames have means of about 101-105, use
197-215 distinct levels, and have modal shares of 2-5 %. A single fixed frame
set applies to every viewpoint. The pattern descriptions come from probing
frames of `hammer/A120`. The card itself says only that the sequence
underlies "18-step phase shifting + Gray-code unwrapping", so the exact role
of each frame index is inferred.

Not emitted:

- the other 49 frames per viewpoint
- `depth_information/`
- phase `.mat` files, meshes, point-cloud CSVs and reconstruction renders
- `training_datasets/`, which holds copies of A_0, some with the background
  zeroed

## Pipeline

1. **`discover.sh`** documents how the pins were made and is not called by
   the other scripts. It lists the pinned tree through the HF tree API,
   requires 50 objects x 6 viewpoints x 52 frames, and writes `pins.tsv`.
   Each row holds a path, a size and the LFS SHA-256, which equals the
   `x-linked-etag` on the resolve redirect.
2. **`download.sh`** fetches `README.md` and the 900 pinned PNGs with curl
   (`-fL`, resumable and stall-bounded, with retries). It rejects any file
   whose size or SHA-256 differs from `pins.tsv`, any PNG whose IHDR is not
   960x960, bit depth 8, colour type 0 and non-interlaced, and a card that no
   longer declares `license: mit`.
3. **`build.sh`** runs `scripts/fpp_frames.py selftest`, then `build`. The
   build applies a strict PNG contract: chunk CRCs, IHDR, consecutive IDAT,
   no PLTE, exact inflated length, filter types 0-4. It is fatal if an image
   is constant, has fewer than 16 levels, has a mode share above 60 %, or
   duplicates another decoded image. Output is the samples,
   `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`, which
   holds per-frame mode-share and distinct-level extremes plus the aggregate
   hash.
4. **`verify.sh`** runs `scripts/fpp_verify.py`, which re-decodes every frame
   with independent code: its own chunk walker, a one-shot inflate and a
   per-byte unfilter. It byte-compares every sample and recomputes every
   index field and statistic. It checks the sample directory against the
   index, and the manifest counts and resource sizes against the realized
   output and `pins.tsv`. Once `AGGREGATE_SHA256` is pinned in
   `scripts/fpp_frames.py`, it also enforces that hash.

The self-test round-trips 57 synthetic PNGs through both decoders. They
cover each filter type alone, mixed filters per row, split IDAT chunks, an
ancillary chunk, and one full 960x960 image. It also requires both decoders
to reject 15 malformed PNGs.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/hf_fppmlbench_virtus_fringe_projection_images_u8/`.
