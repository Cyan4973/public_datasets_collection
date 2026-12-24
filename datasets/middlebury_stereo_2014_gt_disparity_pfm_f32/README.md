# Middlebury Stereo 2014 Full-Resolution Ground-Truth Disparity Maps (float32)

Every public left-view ground-truth disparity map of the Middlebury 2014
stereo datasets (Scharstein, Hirschmüller, Kitajima, Krathwohl, Nesic, Wang,
Westling; GCPR 2014). The maps were acquired with structured light and refined
to subpixel accuracy. Each sample is the complete float32 payload of one
`<Scene>-perfect/disp0.pfm`, copied byte-for-byte.

- Source: <https://vision.middlebury.edu/stereo/data/scenes2014/>
- Scope: the 23 scenes with published ground truth: Adirondack, Backpack,
  Bicycle1, Cable, Classroom1, Couch, Flowers, Jadeplant, Mask, Motorcycle,
  Piano, Pipes, Playroom, Playtable, Recycle, Shelves, Shopvac, Sticks,
  Storage, Sword1, Sword2, Umbrella and Vintage. Each contributes its
  `-perfect` `disp0.pfm`, giving **23 maps, 128,016,864 float32 values,
  512,067,456 bytes**.
- Shape: W 2300–3000, H 1848–2020, about 4.6–6.0 Mvalues per map. Every
  header is `Pf\n<W> <H>\n-0.003922\n` (23 bytes). `width`, `height`,
  `shape` and `pfm_header_bytes` are recorded per index row.
- Download: 23 files, 512,067,985 B, plus the permission page. Each file is
  pinned by size and by the server's `sha256-<hex>` ETag in
  `scripts/resources.tsv`. The ETag was confirmed to equal the content
  sha256 on a sibling file (`Adirondack-perfect/calib.txt`).

## Exclusions

These are left out to keep one regime and avoid near-duplicate siblings:

- `disp1.pfm`: right view, a mirrored sibling of the same scene
- `disp0-sd.pfm`: uncertainty, a different quantity
- `disp0-n.pgm`: occlusion mask
- every `-imperfect` copy: the same scene with realistic rectification, a
  near-duplicate
- the 2021 scenes: different rig, 1920×1080
- the 10 evaluation test scenes the page lists as "GT hidden": Australia,
  Bicycle2, Classroom2, Crusade, Djembe, Hoops, Livingroom, Newkuba, Plants
  and Staircase.

About the test scenes: their `disp0.pfm` URLs do answer if guessed, but the
page does not link them and explicitly hides their ground truth for the
benchmark. Public reachability is not a grant, so they are not fetched.

## Quantity

Each value is the horizontal disparity, in pixels at full resolution, between
the perfectly rectified left and right views. The values are subpixel floats,
roughly 25–450 px depending on the scene. Depth would be `Z = baseline * f /
(d + doffs)` from the scene's `calib.txt`. That conversion is not applied and
`calib.txt` is not collected.

The PFM scale magnitude (0.003922 = 1/255) is only a writer convention. Its
negative sign marks little-endian data. The magnitude is not applied.

## Layout

The raw sample is `H` rows of `W` little-endian float32 values, **in the
PFM's stored row order, which is bottom-to-top**. Nothing is flipped. The
index records `row_order = "bottom_to_top"`.

## Missing values

IEEE `+inf` is the source's unknown-disparity code (occluded pixels, or no
reliable correspondence). It is kept in place: no pixel is dropped or
replaced. Each index row carries `missing_value_code = "+inf"`, `inf_count`
and `inf_fraction`. Index `min`/`max` cover finite values only and are
computed from the stored float32.

Build and verify both reject:

- NaN or -inf anywhere
- a per-map +inf fraction above 0.30
- an overall +inf fraction outside (0, 0.10)
- finite values outside (0, 1500) (the 2014 set's largest search range is Shopvac, calib ndisp=1110, vmax=1100; its true max is 1074.47 px)
- fewer than 10,000 distinct finite values, or under 10% distinct, in a
  subsample
- more than 50% integral values, which would indicate an integer lattice
  rather than subpixel float32

## Scripts

- `download.sh` runs the parser self-test, then re-checks that the permission
  sentence and the 2014 → GCPR 2014 citation mapping are still published. For
  each file it does a one-byte range liveness GET, fetches resumably
  (`curl -fL -C -` with stall detection) into `.part`, checks size and
  sha256, fully decodes and validates, then renames.
- `build.sh` (`scripts/middlebury_pfm.py`) re-hashes each source and parses
  the header as three newline-terminated lines. It requires `Pf`, a negative
  scale and `header_len + W*H*4 == size`, writes the payload unchanged, and
  writes `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify_pfm.py`) is an independently written decoder
  (regex header, chunked `struct` `<f`). It re-parses every source,
  byte-compares the samples, recomputes `inf_count` and finite min/max,
  checks the bands above, duplicates and the manifest counts.

## License

Middlebury grants the permission directly. Verbatim from
<https://vision.middlebury.edu/stereo/data/>:

> We grant permission to use and publish all images and disparity maps on
> this website. However, if you use our datasets, we request that you cite
> the appropriate paper(s): ... [5] for the 2014 and 2021 datasets.

The accepted `middlebury_stereo_2005_2006_fullsize_gt_disparity_u8` recipe
uses the same grant.

Citation [5]: D. Scharstein, H. Hirschmüller, Y. Kitajima, G. Krathwohl,
N. Nesic, X. Wang, and P. Westling. *High-resolution stereo datasets with
subpixel-accurate ground truth.* GCPR 2014, Münster, Germany.

## Novelty

The nearest local family is the 2005/2006 u8 Middlebury recipe. It uses
different files (PNG), different years, an integer-pixel lattice at 8-bit,
and a different ground-truth pipeline. No local or downstream 32-bit stereo
disparity family exists. Nearby f32 dense fields are optical flow
(TartanAir), DEM rasters and DIODE depth. The novelty is new content in a
known modality (dense smooth float rasters), and the Strict v2 gate may find
it close to those families. If it is judged WEAK, it is rejected rather than
padded with `disp1` or `-imperfect` copies.
