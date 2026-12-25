# TartanAir V1 Left-Camera AirSim Segmentation Object IDs (uint8)

Per-pixel segmentation object IDs rendered by the AirSim segmentation camera
for the left camera of the CMU AirLab **TartanAir V1** visual-SLAM simulation
dataset. Each sample is one complete rendered frame: a 480 x 640 uint8 label
map (307,200 values and bytes) in row-major order, exactly as stored upstream.

- Source: <https://huggingface.co/datasets/theairlabcmu/tartanair>, pinned to
  revision `65e00180ea952475878a748543e11e9ec20beaac`. This is the repository
  the official `castacks/tartanair_tools` downloader uses.
- Project page: <https://theairlab.org/tartanair-dataset/>
- Data-type documentation
  (<https://github.com/castacks/tartanair_tools/blob/master/data_type.md>):
  "The segmentation images are saved as a uint8 numpy array. AirSim assigns
  value 0 to 255 to each mesh available in the environment."

## License

- Project page, "Term of use": "This work is licensed under a Creative Commons
  Attribution 4.0 International License." (links to CC BY 4.0).
- Hugging Face dataset card front matter at the pinned revision:
  `license: bsd-3-clause`.

This is the same evidence as for the accepted `tartanair_optical_flow_f32`.
The recipe follows CC BY 4.0 attribution: cite Wang et al., "TartanAir: A
Dataset to Push the Limits of Visual SLAM", IROS 2020 (arXiv:2003.14338).
`download.sh` fails if the HF card license changes, and logs whether the CC BY
4.0 notice is still on the project page.

## What the values are

Values are **categorical** render-engine object IDs, not magnitudes. AirSim
gives each mesh in an Unreal environment an ID from 0 to 255, and the
segmentation camera renders that ID for every pixel. The maps are piecewise
constant, with typically 3-90 distinct IDs per frame (probe: 3-12 in ocean,
6-89 in seasidetown). Each environment has its own mesh-to-ID assignment, so
the same object class can carry different IDs in different environments.
IDs are **not remapped**. The series is declared `native_numeric` label-map
material, the same way the corpus treats COCO panoptic category maps and
FreeSurfer aseg labels.

## What is collected

The release ships left-camera segmentation as 36 archives
`<env>/<Easy|Hard>/seg_left.zip` (18 environments x 2 motion-difficulty
levels, 10.6-494.7 MB each, 4.04 GB in total). All 36 are classic ZIPs with
no ZIP64 records; this was checked on every tail during authoring, and the
parser still accepts ZIP64 defensively. Each archive holds directory
entries, `Pxxx/pose_{left,right}.txt` and one
`Pxxx/seg_left/NNNNNN_left_seg.npy` per frame. `sources.tsv` pins the 36
archives with size, LFS sha256 and xet hash (regenerate with `discover.sh`).
`seg_right.zip`, the stereo sibling, is never touched, and neither are RGB,
depth or flow.

### Selection (deterministic)

The selection is implemented by `plan_slots` / `resolve_slot` in
`scripts/tartanair_seg.py`:

1. Group the `*_left_seg.npy` members of an archive by trajectory and sort the
   trajectory names (n of them). Slot k = 0..11 goes to trajectory index
   `floor((2k+1) n / 24)`. Every archive spreads its 12 frames over its
   trajectories: with 5 trajectories each one gets 2-3 slots, with 12 or more
   each slot lands in a different trajectory.
2. A trajectory with c slots and m frames (sorted by member name) is cut into
   c equal windows. The first candidate of slot j is the window centre
   `floor((2j+1) m / (2c))`.
3. **Skip-and-take-next rule.** If the candidate's most frequent ID covers
   80% or more of its pixels (open sky or water, mostly in `ocean`), it is
   skipped, and the frame 10 positions further on is tried, wrapping inside
   the window, for at most 16 distinct candidates. If all 16 were dominated,
   the least dominated one would be taken and flagged `fallback: true` in the
   index. This rule keeps near-constant views from dominating the family; the
   threshold matches the gate's 80% fill-warning share. In the authoring probe
   it fired once in 24 slots (ocean/Easy P012: shares 0.871, 0.872, 0.858
   skipped, 0.695 taken).

The result is 36 x 12 = **432 frames**, 132,710,400 bytes. Skipped candidate
spans stay cached, so `build.sh` and `verify.sh` re-derive the rule from local
bytes. The realized selection from the first full run
(`downloads/<id>/selection.tsv`) is pinned as `selection.lock.tsv`.
`download.sh` and `verify.sh` compare against it byte for byte.

Realized selection (2026-12-25 run): 432 frames from 325 trajectories. The
skip rule fired in 20 of 432 slots and skipped 59 dominated candidates in
total, with at most 10 in one slot. By environment: endofworld 16, office 12,
office2 11, ocean 6, soulcity 6, oldtown 3, seasonsforest 2,
seasonsforest_winter 2, abandonedfactory 1. Indoor office views of a single
wall are dominated too, not only sky and water. No slot needed the fallback.
Among the selected frames, the largest top-ID share is 0.797. Distinct IDs
per frame have a min/median/max of 2/17/89, and seven frames contain only two
IDs. IDs span the full 0-255 range.

## How the download stays bounded

No archive is fetched whole. `download.sh` uses curl byte ranges only:

1. HF API: revision metadata (identity, public/ungated, card license) and the
   pinned tree listing (every `sources.tsv` row must match).
2. Per archive, the last 65,536 bytes: EOCD, plus the ZIP64 locator and
   record if present.
3. The exact central-directory range: 243 KB-3.5 MB per archive,
   37,057,518 bytes in total.
4. Per slot, the exact span from the candidate's local header to the next
   entry's local header (2-25 KB). The span is validated before it is kept:
   local signature, name, method, CRC32 and sizes must match the central
   directory (or the data descriptor). The data is raw-inflated (wbits -15),
   must end exactly at the compressed size and must pass CRC32. The `.npy`
   header is parsed from its declared length, not assumed to be 128 bytes,
   and must be exactly `{'descr': '|u1', 'fortran_order': False,
   'shape': (480, 640)}`.

Each range request goes through the HF resolver (302 to a signed xet CDN URL).
The redirect must carry `x-repo-commit` equal to the pinned revision and
`x-linked-etag` equal to the archive's pinned LFS sha256. The final response
must be `206` with the exact `Content-Range`. Expected traffic is about 46 MB
in roughly 520-600 requests, well under the anonymous resolver limit.
Re-runs fetch only missing or invalid pieces. Before any network access,
`download.sh` runs the parser self-test (`tartanair_seg.py selftest`), which
uses synthetic ZIPs with dominated frames, a v2 `.npy` header, a corrupted
span, a wrong dtype, and a 70,000-entry ZIP64 archive.

## Conversion

`build.sh` re-derives the selection from the cached tails, central
directories and candidate spans, and checks it against `selection.tsv`. It
then inflates each selected member, validates it, and writes the 307,200 ID
bytes unchanged to
`samples/<id>/tartanair_left_camera_segmentation_ids_u8/<env>__<Easy|Hard>__<Pxxx>__<NNNNNN>.u8`.
The axes are (image_row, image_column), in C order. The index records the
environment, trajectory, frame, slot, candidate rank, skipped count, min/max,
distinct ID count, and the top ID with its share.

`verify.sh` independently repeats the plan and the dominance rule with a
one-shot decoder and a different counting method. It byte-compares every
sample, recomputes the index statistics from the stored bytes, rejects
constant frames and duplicate payloads, requires every dominated selected
frame to be flagged as fallback, and checks `sample_count` /
`total_size_bytes` against this manifest.

Missing values: none exist. Every pixel carries a rendered ID, and 0 is an
ordinary label. Nothing is dropped or imputed.

## Caveats

- **Categorical labels.** The IDs have no magnitude meaning. The material is
  useful as piecewise-constant label-map data (long runs, few symbols per
  frame), not as a measured quantity.
- **Synthetic.** The maps are rendered by Unreal Engine + AirSim, not
  annotated by hand and not measured.
- **Same upstream archive family as an accepted recipe.**
  `tartanair_optical_flow_f32` takes float32 flow from the same HF repository.
  This recipe uses different archives (`seg_left.zip`), a different quantity
  (object IDs, not displacement) and a different width (8-bit).

## Running

```bash
bash staging/tartanair_v1_seg_left_airsim_semantic_label_ids_u8/download.sh   # ~46 MB of range requests
bash staging/tartanair_v1_seg_left_airsim_semantic_label_ids_u8/build.sh
bash staging/tartanair_v1_seg_left_airsim_semantic_label_ids_u8/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/tartanair_v1_seg_left_airsim_semantic_label_ids_u8/`.
