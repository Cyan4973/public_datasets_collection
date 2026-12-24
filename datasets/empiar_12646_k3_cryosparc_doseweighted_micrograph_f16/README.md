# EMPIAR-12646 K3 motion-corrected dose-weighted micrographs (IEEE binary16)

Twenty whole single-particle cryo-EM micrographs from EMPIAR-12646
("Micrographs of phosphorylated Cyclin D1 bound DDB1-AMBRA1 WD40 complex",
Su & Stjepanovic, released 2026-07-01). Each is the motion-corrected,
dose-weighted sum of a 50-frame Gatan K3 counting-mode movie (59.9 e/A^2 in
2.5 s, 0.85 A pixels), written by RELION's own MotionCor2 implementation as an
MRC2014 **mode 12** file: a 1024-byte header and 5760 x 4092 little-endian
IEEE-754 binary16 values. The data block of each file is emitted unchanged.

Note on the id: the candidate id says "cryosparc", but the entry and the file
headers (label `Relion 15-Mar-24 ...`) show that RELION wrote the files. The id
is kept as assigned by the pipeline; the manifest and this README describe the
actual provenance.

## Source and licence

- Entry: https://www.ebi.ac.uk/empiar/EMPIAR-12646/ (DOI 10.6019/EMPIAR-12646;
  related maps EMD-60925, EMD-63847)
- Files: https://ftp.ebi.ac.uk/empiar/world_availability/12646/data/micrographs/
  (6,120 files `20240314LM_00001.mrc` .. `20240314LM_06120.mrc`, each 47,140,864
  bytes; data/ holds nothing else: no particle stacks, maps or
  non-dose-weighted variants)
- Licence: CC0-1.0. EMPIAR FAQ (https://www.ebi.ac.uk/empiar/faq): "All data
  in EMPIAR is freely and publicly available to the global community under the
  CC0 license". `download.sh` re-checks this sentence.

## Selection

The 20 files sit at the bin centres of 20 equal bins over the 6,120 name-sorted
micrographs: 0-based listing index `floor((2s+1)*6120/40)`, s = 0..19, which
gives file numbers 154, 460, 766, ..., 5968. They cover both acquisition days
(RELION labels 15-Mar-24 and 16-Mar-24). Twenty whole files (942.8 MB) is the
largest round count under the 1 GB primary cap. Nothing is cropped or tiled.

`discover.sh` reproduces `scripts/k3_micrographs.tsv`. It reads the listing,
then uses range requests to record for each selected file the HEAD size, the
SHA-256 of the 1024-byte header, and the SHA-256 of the 64 KiB starting at
centre row 2046. EMPIAR publishes no checksums. The whole-file SHA-256 column is
was filled in from the first verified download (2026-12-23, every file passing
the header and data checks) and is now enforced by download, build and verify.

## Layout and validation

Each file has a header with NX/NY/NZ = 5760/4092/1, MODE 12, NSYMBT 0, cell
4896 x 3478.2 x 1 A, the 'MAP ' tag, the little-endian stamp 0x44 0x41, and
one RELION label. Data starts at byte 1024.

- `download.sh` fetches the entry JSON (checks the imageset: 16 BIT FLOAT,
  5760x4092, 0.85 A, 6,120 images), the FAQ (licence sentence) and the listing.
  Then, for each pinned file, it first range-GETs bytes 0-1023. That header
  must match the pinned SHA-256 and parse as mode 12. EMPIAR's voxel_type field
  is not trusted on its own: EMPIAR-12561 is labelled 16 BIT FLOAT but holds
  mode-2 float32. After the gate it downloads the whole file with resumable,
  stall-bounded curl (`-C -`, `--retry-all-errors`, `--speed-limit/--speed-time`,
  no `--max-time`) into a `.part` file. It then runs the full semantic check
  before renaming.
- The EBI front end answers intermittent 502/503 errors. One backend served a
  listing that lacked four names (00248, 00462, 00636, 03000; none of them
  pinned). The listing check therefore accepts a subset of the canonical
  00001..06120 range with at most 20 names missing, provided all pins are
  present.
- Data checks are the same in download, build and verify. They are computed
  from a histogram of the stored 16-bit patterns, each decoded with
  `struct '<e'`: no NaN/Inf, values in (-10, 1000), mean in 2..10 and within 2 %
  of header DMEAN, sd in 0.3..5, at least 500 distinct values, a modal value
  covering at most 1 % of pixels, at most 5 % of pixels equal to their left
  neighbour, no constant row, at most 16 duplicated rows, and no duplicate
  payloads.
- `verify.sh` byte-compares every sample against its source file and rebuilds
  every index row. It repeats min/max/mean in an independent row-wise
  `struct.unpack('<5760e')` pass and checks the manifest counts.

## Output

- `samples/<id>/k3_doseweighted_micrograph_f16/slotNN_20240314LM_NNNNN.f16`:
  47,139,840 bytes each, 4092 rows x 5760 columns, x fastest, little-endian
  IEEE binary16 (`float_format = "ieee754"`).
- `index/<id>/samples.jsonl`: one row per sample with the standard fields plus
  header statistics, stored-value min/max/mean/sd, distinct count, modal value,
  equal-left fraction, duplicate/constant rows and SHA-256.
- 20 samples, 471,398,400 values, 942,796,800 bytes.

## Probe statistics (2026-12-23)

The probes were 1000-row slices of files 00154, 03061 and 05968. Values ranged
from 2.04 to 16.0, mean 4.70-4.75, sd about 0.64, with about 1,830 distinct
values per 5.76M pixels and no NaN, zero or negative values. Header DMIN/DMAX
of whole files are about 0.16-0.45 and 26-32. An early Strict v2 gate
(`zlsim.py gate`) on those slices returned verdict OK: the nearest family was
`nasa_heliocloud_gold_l1a_cha_photon_x_pixel_u16` at fdist 0.24, with no clone,
best_bf 1.675 and a production gap of -1.5 %.

## Scripts

`scripts/k3_micrographs.py` (pure standard library) implements every check,
build and verify. `scripts/k3_micrographs.tsv` holds the pins.
