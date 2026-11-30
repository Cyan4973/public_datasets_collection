# EMPIAR-10017 Beta-Galactosidase Cryo-EM Micrographs from an FEI Falcon II Integrating Detector Float32

14 complete 4096x4096 cryo-EM micrographs of beta-galactosidase from
[EMPIAR-10017](https://www.ebi.ac.uk/empiar/EMPIAR-10017/), each stored by the
depositor as MRC mode 2 (little-endian IEEE-754 float32) and emitted here
unchanged: one raw 67,108,864-byte float32 sample per micrograph,
939,524,096 bytes in total, from 939,538,432 downloaded micrograph bytes.

- Series: `falcon_micrograph_f32` (primary, `native_numeric`, float32 LE)
- Samples: 14, shape `[4096, 4096]` (rows, columns), x fastest
- Download: 14 whole MRC files of 67,109,888 bytes plus three small
  metadata pages (entry JSON, FAQ, `data/` listing)

## Licence

CC0-1.0. The EMPIAR FAQ (<https://www.ebi.ac.uk/empiar/faq>) states: "All data
in EMPIAR is freely and publicly available to the global community under the
CC0 license". `download.sh` fetches the FAQ and fails if that sentence
disappears. The same archive-wide grant backs the accepted
`empiar_10511_k2_counting_movie_frames_u8`, `empiar_10318_microed_diffraction_frames_u16`
and the EMPIAR SBF-SEM recipes. Cite DOI 10.6019/EMPIAR-10017 and Scheres,
J Struct Biol 189:114 (2015) as good practice.

## What is collected

EMPIAR-10017 ("Beta-galactosidase Falcon-II micrographs plus manually selected
coordinates by Richard Henderson", deposited by S. Scheres, MRC LMB) has one
imageset: 84 single-frame MRC micrographs, 32 BIT FLOAT, 4096x4096, 1.77 A
pixels. Each is "the average, without any realignment, of 24 raw movie frames
(accumulating 24 electron per squared Angstrom in a 1.5 second exposure)"
recorded on an FEI Falcon II in integrating mode. Each also has a `.coord`
particle-pick text file, which is not fetched.

The 14 micrographs are the bin centres of 14 equal bins over the 84
name-sorted files (listing indices 3, 9, ..., 81). They span both sessions,
2012-06-12 15:14 to 2012-06-13 10:16. 14 is the largest number of whole files
under the 1 GB primary cap. Files are never cropped or tiled.

| slot | listing index | file |
| ---: | ---: | --- |
| 0 | 3 | Falcon_2012_06_12-15_14_01_0.mrc |
| 1 | 9 | Falcon_2012_06_12-15_41_22_0.mrc |
| 2 | 15 | Falcon_2012_06_12-16_48_06_0.mrc |
| 3 | 21 | Falcon_2012_06_12-17_17_05_0.mrc |
| 4 | 27 | Falcon_2012_06_12-17_46_08_0.mrc |
| 5 | 33 | Falcon_2012_06_12-19_07_37_0.mrc |
| 6 | 39 | Falcon_2012_06_13-00_24_19_0.mrc |
| 7 | 45 | Falcon_2012_06_13-01_10_55_0.mrc |
| 8 | 51 | Falcon_2012_06_13-01_45_42_0.mrc |
| 9 | 57 | Falcon_2012_06_13-02_30_25_0.mrc |
| 10 | 63 | Falcon_2012_06_13-02_50_10_0.mrc |
| 11 | 69 | Falcon_2012_06_13-03_14_23_0.mrc |
| 12 | 75 | Falcon_2012_06_13-09_07_00_0.mrc |
| 13 | 81 | Falcon_2012_06_13-10_16_22_0.mrc |

## Why this material

The local corpus has electron-microscopy families, but none at 32 bits and none
from an integrating detector:

- `empiar_10511_k2_counting_movie_frames_u8`: sparse per-frame electron counts
  (mean about 0.9 e/pixel, mostly 0/1/2), 8-bit
- `zenodo_tem_tilt_series_i16`, `zenodo_cryoet_tilt_series_i16`: 16-bit
  integer tomography tilt images
- `empiar_10318_microed_diffraction_frames_u16`: diffraction patterns
- `empiar_10994_*`, `empiar_13192_*`: SBF-SEM backscatter slices, 8/16-bit

These micrographs are dense, gain-normalized float intensities around 7e4 with
shot noise (sd about 2,700), a weak low-frequency particle and ice contrast,
and fractional values that fill the float32 mantissa. Rank the novelty
honestly: same broad modality as the EM families above (cryo-EM imaging), with
a new detector regime (integrating Falcon II frame averages) and a new width.
It is not a new modality. A dense noisy float field could sit close to other
dense noisy f32 images under `zlsim`; the build-phase gate verdict decides.

## Decode

Each file is an MRC2014 single section:

- bytes 0-1023: header. Every one of the 84 files was range-probed and has
  NX/NY/NZ = 4096/4096/1, MODE = 2, NSTART = 0, MX/MY/MZ = 4096/4096/1, cell
  0,0,0,90,90,90, MAPC/R/S = 1/2/3, ISPG = 0, NSYMBT = 0, zero extra bytes,
  origin 0, `MAP ` with stamp `44 41 00 00` (little-endian), NLABL = 10 with
  blank labels. DMEAN is 66,291-78,529, DMIN 1,999-2,626, DMAX 78,940-96,913
  over all 84.
- bytes 1024-67,109,887: 16,777,216 float32 values, row-major, x fastest.

The sample is the data block copied verbatim. No byte swap, scaling or
rounding is applied.

## Structure seen in the probe

Range windows (5 x 256 KiB from `Falcon_2012_06_12-14_33_35_0.mrc`, not one of
the selected files) showed:

- values 57,445-84,843, mean about 70,800, sd 2,670-2,910, no NaN/Inf
- every row ends with a constant run of 108 pixels (columns 3988-4095) and
  starts with a constant run of 69 pixels (columns 0-68), each run with its
  own per-row value. The trailing value is not a copy of column 3987.
- the 16 rows of the top window (rows 0-15) are identical: border-row
  replication
- in the interior windows (rows 1000, 2048, 3500) about 61,100 of 65,536
  values are distinct

## Structure measured on the 14 built samples

The full frames show the border replication is wider than the probe windows
suggested. It is identical in all 14 micrographs:

- rows 0-96 are identical (96 duplicate rows), rows 4009-4095 are identical
  (86 duplicate rows), and no row inside 97-4008 duplicates its predecessor:
  182 duplicate rows per frame (`duplicate_rows` = 182)
- every non-replicated row has a leading constant run of 69 pixels and a
  trailing run of 108 pixels (one frame has a 109-pixel trailing run in one
  row by chance): `left_pad_max` = 69, `right_pad_max` = 108
- pixels equal to their left neighbour: 4.27 % (`equal_left_fraction`)
- pixels that repeat a neighbour (left neighbour or the row above, the
  redundant edge fill): about 8.5 %. The unpadded image area is about
  3,912 x 3,919 pixels, roughly 91.5 % of the frame.
- the most common value is the trailing pad value of the replicated top
  block (97 rows x 108 columns = 10,476 copies plus chance repeats), giving
  `modal_count` 10,477-10,583, i.e. 0.063 % of pixels. The next few are the
  pad values of the other replicated corners (about 9.4k, 6.7k and 6.0k).
  After those, the 5th most common value occurs about 230 times.

This explains the screener's repeated values. Within a 64 KiB border window a
value appears 1,728 times (16 rows x 108 columns); in an interior window it
appears 108 times. This is edge fill from the original processing, about
8.5 % of pixels. There is no scattered defect-pixel replacement: outside the
edge runs, no value is over-represented. The fill is kept as deposited and
quantified per sample in the index. Because the float32 ULP near 7e4 is
2^-7, any value also recurs a few times per frame by chance. The bit-pattern
bucket count (`max_bucket_count`) bounds every value's frequency.

## Pins and validation

`discover.sh` (metadata only, about 1 MB) produced
`scripts/falcon_micrographs.tsv`: file name, size, header SHA-256, and SHA-256
of the 64 KiB at the start of row 2048. EMPIAR publishes no checksums for this
entry, so whole-file SHA-256 values were recorded from the first verified
download (2026-11-30, cross-checked with `sha256sum`) and are enforced by build
and verify. `download.sh` re-checks the
listing so the selection still reproduces, resumes `.part` files with
stall-bounded curl, and validates every file (pins, header, data statistics)
before moving it into place. The thresholds are in the manifest's
`deterministic_notes` and `missing_value_policy`. `verify.sh` re-derives
every sample from the downloaded MRC, byte-compares it, recomputes statistics
plus a second struct-based min/max/mean pass, rebuilds the index rows, and
checks the sample directory and the manifest totals.

`python3 -I scripts/falcon_micrographs.py selftest` checks the header parser
and the statistics on synthetic inputs (padding runs, a duplicate row,
NaN rejection, constant-block rejection, NSYMBT rejection).

## Caveats

- Only 84 micrographs exist; 14 whole files is the cap-limited maximum.
- One specimen, one detector, one session pair. That gives homogeneity, but
  content diversity within the family is limited.
- The edge padding and duplicated border rows are a processing artefact. They
  are kept because they are part of the deposited record and make up about
  8.5 % of pixels, the same layout in every frame. A compressor will find
  them trivially. They inflate the compressibility of the whole frame
  slightly relative to the noisy interior.
