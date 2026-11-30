# BioImage Archive S-BIAD608: MINFLUX 2-D live-cell kinesin localisations (x, y float64)

Single-fluorophore MINFLUX position estimates from Deguchi et al., *Direct
observation of motor protein stepping in living cells using MINFLUX* (Science
2023), deposited as BioImage Archive study
[S-BIAD608](https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD608)
under **CC0** (study attribute `License: CC0` in `S-BIAD608.json`).

## Material

The Abberior MINFLUX microscope tracks one fluorophore on a HaloTag-labelled
kinesin-1 motor. It runs a 4-iteration targeted-coordinate scheme and writes
one structured record per localisation attempt to an Imspector `.npy` export.
This recipe keeps the **final-iteration lateral position** `itr[3].loc[0:2]`
(metres, float64) of each record the instrument flags valid (`vld`). The values
form nm-precision staircase tracks (kinesin 8/16 nm steps) on a µm-scale
offset. Each file holds many short tracks (`tid`) in acquisition order.

Scope is the study component **"2D tracking live cells"** (all four sets use
acquisition "2D tracking high laser power"):

| set | construct / cells | npy files | npy schema |
|---|---|---|---|
| 06_FullLength | full-length HaloTag-KIF5B, U2OS | 10 | Imspector 2022 (830 B) |
| 07_K560N_U2OS | HaloTag-K560, U2OS | 160 | 30 × 2021 (718 B), 130 × 2022 |
| 08_K560N_neuron | HaloTag-K560, mouse cortical neurons | 9 | 2022 |
| 09_K560C_U2OS_8nm_steps | K560-HaloTag, U2OS | 8 | 2022 |

In total there are 187 npy files and 10,852,008 records (6,500 to 420,031 per
file, median 38,340).

Realized build (2026-11-30): 187 samples, 7,962,339 valid localisations,
15,924,678 float64 values, 127,397,424 bytes (median 58,672 values per sample);
no file dropped. All 157 files in the 2022 schema are 100% valid: Imspector 2022
exports keep only valid records. The 30 files of set 07 in the 2021 schema keep
the rejected attempts as NaN records, with 3.0% to 67% valid
(2,673 to 131,381 valid per file). Only the `vld` flag is used to filter, in
both schemas.

Excluded:
- motor-PAINT fixed-cell sets 01–05 and 3-D sets 10–12, which are a different
  regime (fixed samples, or a z axis with a different iteration scheme)
- all `_sml.mat` post-processed tables
- confocal TIFFs
- every other npy field: `tim`/`tic` (widened integer clock), `tid`, `efo`,
  `efc`, `cfr`, `dcr`, iterations 0–2, and so on

## Output

- One sample per npy file: `samples/<id>/minflux_localization_xy_f64/<set>__<member>.f64`.
  Each holds interleaved `[x0, y0, x1, y1, …]` little-endian IEEE-754 float64
  values in metres.
- `index/<id>/samples.jsonl` has the standard fields plus provenance: source
  zip and member, schema, record/valid/track counts, min/max per axis, and
  sha256.
- `filtered/<id>/build_stats.json` holds per-file valid fractions and any
  dropped files.

## Decoding

`scripts/npy_struct.py` is a pure-stdlib npy reader. It handles header
versions 1.0, 2.0 and 3.0, requires `fortran_order=False` and a 1-D shape, and
computes packed offsets for nested structured `descr`. Offsets come from each
file's own header, so both Imspector schemas go through the same code. Members
are streamed with `zipfile.ZipFile.open()` and never extracted; set 07 alone
inflates to 7.7 GB.

Per record:
- `itr[3].itr` must equal 3, the last iteration.
- valid records must have `z == 0.0`. The recipe asserts this and drops z.
- invalid records carry NaN positions and are skipped.

`build.sh` first runs `scripts/selftest.py`. It builds synthetic Deflate zips
holding both schemas, with v1.0 and v2.0 headers and decoy positions in
iterations 0–2. It checks extraction against expected values and checks that a
wrong iteration index and a non-zero z are rejected.

## Scripts

- `download.sh` does the following:
  - fetches the study JSON and checks accession, CC0 and title
  - fetches the 2-D live file list and checks the set descriptions
  - downloads the four zips (1,549,744,109 bytes) with resumable curl
    (`-C -`, stall detection, no `--max-time`) into `.part` files
  - validates the pinned size, the zip central directory against
    `scripts/members.tsv` (names, sizes, CRC-32, offsets, Deflate), and every
    npy header (itemsize, record count, size consistency)
  - checks each zip's SHA-256 against the value pinned from the first
    validated download (also in the manifest) and writes a sidecar
- `build.sh` runs the self-test, then `scripts/build_samples.py`. It works from
  local zips only. Reading each member to EOF makes zipfile check its CRC-32.
- `verify.sh` runs `scripts/verify_samples.py`. That script has its own header
  and descr walker and reads the fields of each record with `unpack_from`. It
  re-derives every sample and byte-compares it, and checks:
  - record and valid counts
  - finiteness and |x|, |y| < 1e-3 m
  - x and y are not constant
  - index min/max computed from the stored float64
  - sha256
  - that every pinned member is either emitted or documented as dropped
  - manifest totals and the acceptance floor
- `scripts/discover_members.py` documents how `members.tsv` was resolved, from
  range reads of each zip's central directory and of each member's head.

## Caveats

- Downloading the whole zips is required because the members are Deflate
  streams. Only 16 of the 718–830 bytes in each record are kept, so the
  primary output (127 MB) is about 8% of the download (1.55 GB). The `_sml.mat` inside the 07
  zip adds 272 MB that is never read.
- These are processed instrument estimates with a near-constant exponent
  (µm offsets). Byte-level breadth against other 64-bit position families
  (vehicle ECEF, lon/lat tracks, camera poses) is decided by `zlsim`.
  The builder's run on 2026-11-30 (`zlsim.py gate`) gave the verdict **OK**,
  not redundant: own ratio 1.336, nearest family
  `tern_ozflux_l3_eddy_covariance_fluxes_f64:ozflux_l3_fh_f64` at distance
  0.0614 (threshold 0.05) with 12.6% compression loss. No position or
  trajectory family appears among the 10 nearest. Mode share is 0.0004.
