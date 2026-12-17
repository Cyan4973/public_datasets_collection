# NeuroVault IBC single-subject fMRI GLM Z maps (float64)

This recipe collects 50 complete single-subject Z-statistic maps from NeuroVault
collection 6618. The collection is the Individual Brain Charting (IBC) dataset
extension, second release (Pinho et al. 2020, Scientific Data,
doi:10.1038/s41597-020-00670-4). Each map is the voxelwise Z statistic of one
first-level GLM contrast for one subject, one session/run and one task contrast.
nilearn computed the maps and wrote them natively as NIfTI-1 float64
(datatype 64) on the 1.5 mm isotropic MNI grid, 105 x 127 x 105 = 1,400,175 voxels.
Voxels outside the analysis brain mask are exact 0.0.

The recipe emits each map whole as one little-endian float64 sample. The stored
voxel bytes are copied verbatim in x-fastest order. There is no masking, cropping,
tiling or width change.

## License

The NeuroVault FAQ, item 13, says: "All data in NeuroVault (with exclusion of
private collections) is distributed under CC0 license." Collection 6618 is public
(`private: false`). `download.sh` re-fetches the FAQ and fails if that sentence is
missing.

## Selection

All 9,532 images in the collection are typed `Z map` / `single-subject`. Their
names have the form `sub-XX_ses-YY_task-<task>_<kind>_<contrast>`. There are
three kinds:

- `dir-ap`: 3,505 per-session maps
- `dir-pa`: 3,975 per-session maps
- `ffx`: 2,052 fixed-effects maps pooled across sessions

The pooled ffx maps are a different estimation stage, so they are excluded. Only
per-session maps are used.

`scripts/select_maps.py` makes a deterministic choice from the full paged API
listing. `discover.sh` re-runs the choice and checks that it reproduces
`selection.tsv` byte for byte. The rules are:

- for every one of the 25 tasks, in sorted order, take 2 maps;
- the 2 maps come from two distinct subjects, using a global round-robin over
  subjects;
- the 2 maps have distinct canonical contrasts. The canonical form drops a
  leading `run-NN_` token and treats sign-reversed `a-b`/`b-a` as one contrast,
  which rules out run repeats and sign flips of the same contrast;
- within a (subject, task, contrast) bucket, keep the lowest API id. This means
  session repeats such as `_1`/`_2` basenames are never both taken.

The result is 50 maps covering 13 subjects, 25 tasks and 50 distinct contrasts,
with 152,829,169 compressed bytes to download. Files are keyed by API id, never
by basename, because basenames repeat across subjects.

## Validation

`download.sh` fetches the maps one at a time with resumable curl. For each image
it first fetches the API record and checks that it matches `selection.tsv`
(name, file_size, URL, map type, analysis level, task, subject). It then fetches
the map and rejects it unless all of the following hold:

- the size matches the pinned API `file_size`;
- the gzip stream is intact;
- the NIfTI-1 header has little-endian `sizeof_hdr` 348, magic `n+1`,
  `dim=(3,105,127,105)`, datatype 64, bitpix 64, 1.5 mm voxels, `vox_offset` 352,
  `scl_slope` in {0,1}, `scl_inter` 0, no extensions, and a descrip that starts
  with `stat of contrast`;
- the decompressed length is exact;
- every voxel is finite;
- the map has both signs, at least 5% nonzero voxels and at least 10,000 distinct
  values.

It then records the SHA-256 of each map in `checksums.tsv`. `build.sh` and
`verify.sh` re-check those hashes. `verify.sh` also re-decodes every source map,
compares it byte for byte with its sample, and recomputes the index statistics
(min/max from the stored float64, zero fraction, distinct count). Finally it
checks the floors, the 1 GB cap and the manifest totals.

## Expected output

- 50 samples of 11,201,400 bytes each: 560,070,000 bytes and 70,008,750 values.
- Probe map 360527 (`left-right_button_press`) had 73.4% zeros, a zlib-9 ratio of
  3.80 and 368,088 distinct nonzero values. None of its nonzero voxels are
  float32-exact.

## Usage

```bash
bash staging/neurovault_ibc_single_subject_zmap_f64/download.sh
bash staging/neurovault_ibc_single_subject_zmap_f64/build.sh
bash staging/neurovault_ibc_single_subject_zmap_f64/verify.sh
```

Logs are written to `.data/logs/neurovault_ibc_single_subject_zmap_f64/`.

## Caveats

- The Z maps are derived statistics, not raw acquisitions. They are, however, the
  hosted CC0 artifact, computed natively in float64.
- Contrasts differ across paradigms, but the quantity (unitless Z), the grid, the
  pipeline and the dtype are the same for every map.
- The realized build shows an identical zero fraction (0.734450, i.e. 1,028,358
  of 1,400,175 voxels) in all 50 maps: the IBC pipeline applies one common
  analysis mask on the MNI grid, so the zero/nonzero layout is shared across
  samples and only the in-mask values differ.

## Realized output

- 50 samples, 70,008,750 values, 560,070,000 bytes; 13 subjects, 25 tasks.
- zlib-6 ratio per map 3.739 to 3.793 (median 3.757); global Z range
  -13.737 to 17.992.
