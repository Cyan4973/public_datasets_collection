# AusAEM WA 2020-21 TEMPEST AEM: HPRG-corrected X/Z decay windows (float32)

Fixed-wing **time-domain airborne electromagnetic** (AEM) receiver data from
the Geoscience Australia / Geological Survey of Western Australia AusAEM WA
2020-21 survey, Eastern Goldfields and East Yilgarn blocks (CGG Aviation,
25 Hz TEMPEST, Cessna 208B VH-FHY, 20 km traverse spacing, 120 m nominal
terrain clearance).

Every 0.2 s fiducial, the towed receiver bird records the secondary B-field
decay after each transmitter turn-off in 15 log-spaced off-time windows
(centres 0.013 to 16.055 ms), for the in-line horizontal (X) and vertical (Z)
coils. The contractor's final channels `EMX_HPRG` and `EMZ_HPRG` are corrected
for transmitter height, pitch, roll and Tx-Rx geometry and normalised to a
1 A, 1 m², 100 % duty-cycle square wave, in fT. Each row is one
ground-conductivity transient decay curve.

## Output

| series | content | sample |
|---|---|---|
| `emz_hprg_f32` | `EMZ_HPRG[1:15]`, fT | one traverse flight line: fiducial x 15 windows, row-major |
| `emx_hprg_f32` | `EMX_HPRG[1:15]`, fT | same lines and fiducials as `emz_hprg_f32` |

Samples: `samples/<id>/<series>/<block>_L<line>.bin`, little-endian IEEE-754
float32. Both series are primary.

Realized scope: 91 traverse-line samples per series (27 Eastern Goldfields +
64 East Yilgarn, where some line numbers are split into parts such as
1001001/1001002), 1,503,939 fiducial rows, 22,559,085 values and
90,236,340 B per series (180,472,680 B in total). No row had a NULL HPRG
window. Per-sample size ranges from 68,355 to 434,790 values.

## Source and licence

- eCat 144621, UUID `e0c85080-a1ab-4841-8bec-c0b060ca5809`. Its ISO 19115-3
  record states *Creative Commons Attribution 4.0 International Licence*
  (`urn:ga-licences:232`) and links the archive
  `https://d28rz98at9flks.cloudfront.net/144621/144621_00_0.zip`
  (4,537,897,542 B, Last-Modified 2021-02-03). `download.sh` re-fetches the
  record and requires the licence title, URL and UUID.
- Only six members of the 4.5 GB zip are fetched by HTTP range (about
  530.7 MB in total): the two EM located-data files (`*_Final_EM.dat`, raw
  deflate, 160.3 MB + 370.1 MB compressed, 596.5 MB + 1,333.3 MB inflated)
  and their `.dfn` (ASEG-GDF2 field definitions) and `.des` (survey
  description) files. Offsets, sizes and CRC-32 values are pinned in
  `members.tsv` and cross-checked against the pinned SHA-256 of the zip64
  central directory. Each local header is re-read at download time, so the
  data start is never taken from the probe alone.

## Decode

`.dat` records are fixed-width ASCII of 1,216 characters plus CRLF (both
member sizes are exact multiples of 1,218: 489,766 and 1,094,650 records).
The column layout is derived from the `.dfn` (58 DEFN fields, 114 values per
record). `EMX_HPRG` is characters 496-675 (tokens 51-65) and `EMZ_HPRG` is
characters 946-1125 (tokens 90-104). The build asserts these positions
against the DEFN order and checks every row's fixed-width slices against its
whitespace tokens. Any mismatch is fatal.

Selection and missing values:

- **Traverse lines only**, taken from the `.des` line numbering (Eastern
  Goldfields 2017001-2043001, East Yilgarn 1001001-1043002). Repeat lines
  (91xxxxxx: repeated passes over one test line) and pre/post zero lines
  (902xxxxx/905xxxxx: high-altitude system-calibration lines with near-zero
  ground response) are excluded as a different regime.
- A fiducial row is dropped from **both** series if any of its 30 HPRG
  window values equals the `.dfn` NULL `-999.999999`. The count is recorded
  per sample.
- Not emitted: the `*_NonHPRG` duplicates and the sferics, powerline, VLF,
  primary-field and geometry-factor channels.

Precision: float32 keeps all six published decimals only for |v| < 16 fT
(ulp 2^-20). The realized build has no value at or above that bound
(`values_abs_ge_16 = 0`; Z range -3.03 to 12.68 fT, X range -0.70 to
14.82 fT), so every published F12.6 value round-trips. Index min/max are
computed from the stored float32.

## Scripts

- `download.sh`: licence check, central-directory check, then chunked,
  resumable, 206-validated range GETs of each member, followed by
  `scripts/aem_zip.py check-entry`, which checks the deflate EOF at the exact
  compressed size, the CRC-32, the inflated size and the record structure.
  Expected download size is about 531 MB.
- `build.sh` runs `scripts/build_aem.py`: it stream-inflates, parses, and
  writes the samples, `samples.jsonl` and `build_summary.json`. It uses local
  files only.
- `verify.sh` runs `scripts/verify_aem.py`, an independent re-derivation
  (whitespace tokenizer, string-level NULL test, `struct.pack`, fixed line
  ranges). It requires byte-identical samples, an exact index, and manifest
  counts equal to the realized output. It rejects NaN/inf, surviving
  sentinels, constant samples and stray files.

## Novelty

This is the first airborne time-domain EM material in the corpus.
`novelty.py` finds no TEMPEST/AusAEM/AEM recipe, registry, ledger or
downstream entry; the only "electromagnetic" hit is the ASCAD side-channel
oscilloscope family, which is unrelated. The scout's zlsim pre-screen put the
nearest 32-bit families at 0.10-0.13 percentile distance.
