# USGS SPCMSC Erda 92 digitized analog boomer profile uint8 development

## Outcome

Accepted `usgs_spcmsc_erda92_digitized_analog_boomer_profile_u8`. It is the
first local family of scanned analog seismic-reflection paper charts. Each
sample is one complete survey line from the USGS St. Petersburg Coastal and
Marine Science Center data release doi:10.5066/F7RV0N0X (Bosse, Flocks and
Forde, 2018). The line is stored trace-major as the 8-bit grey level of the
published Image to SEG-Y raster.

This family is distinct from the digital sub-bottom families
(`usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16`,
`zenodo_leconte_chirp_segy_f32`), the post-stack seismic family
(`usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16`) and the digital sidescan
release from the same host (`usgs_grandbay_klein3900_sidescan_xtf_u16`). The
material is a sparse, anti-aliased image of a 1992 Huntec boomer paper record,
not digitally recorded acoustic amplitudes.

## Source and rights

- Source: `https://coastal.er.usgs.gov/data-release/doi-F7RV0N0X/data/`,
  `Erda_SEGY_92-2.zip` (1,356,833,617 bytes, 70 `.seg` lines) and
  `Erda_SEGY_92-4.zip` (246,026,792 bytes, 29 `.seg` lines), both
  Last-Modified 2019-05-02
- Pinning:
  - central directories by SHA-256 (`d34a914d…`, `56f78fba…`)
  - per-member offsets, sizes and CRC32 in `sources.tsv`
  - FGDC metadata `Erda92_metadata.txt` by SHA-256 `cffec8a6…`
- License: U.S. Government public domain. The metadata says "Access_Constraints:
  None. These data are held in the public domain. Use_Constraints: Public
  domain data from the U.S. Government are freely redistributable with proper
  metadata and source attribution." Its Distribution section lists both SEG-Y
  archives.

## Shape and conversion

- Capture and processing (metadata):
  - paper rolls scanned on a Crystal TX 40" continuous scanner as 1-bit
    adaptive black-and-white TIFF at 200 dpi
  - reprocessed in Photoshop CC 2017 to 210 dpi 8-bit grayscale,
    skew-corrected and cropped
  - exported to SEG-Y rev 0 with Chesapeake Image to SEG-Y V2.2: one trace per
    pixel column, one sample per pixel row, dt = record length / rows
- What the values mean: the intermediate grey levels are therefore mostly
  anti-aliased edges from that resampling rather than optical ink density.
  0 is blank paper and 255 is solid ink.
- Container scaling: Image to SEG-Y writes each pixel as big-endian int16
  `pixel × 128` (format code 3). The recipe stores `v >> 7` as uint8, the exact
  inverse of that factor. Build fails on any negative or non-multiple-of-128
  sample, a format code other than 3, extended textual headers, or a size
  mismatch.
- Not emitted: the textual, binary and 240-byte trace headers (navigation,
  shot numbers).
- Natural record: one `.seg` member (one trackline, or one roll segment of
  it), all traces in file order, shape `[traces, ns]`.
- Selection: index `floor((i + 0.5) · 99 / 13)` over the 99 members sorted by
  name. 13 is the largest even spacing under the 1 GB cap; 14 or 15 lines
  would be about 1.03 GB.
- Download: only the 13 member byte ranges plus archive tails, 200.3 MB.

## Accepted output

- Primary samples: 13 (92-2 lines 10d, 14a, 17b, 1a, 3b, 5b, 6f, 9a, 9h;
  92-4 lines 10b, 15a, 2, 8)
- Primary values = bytes: 919,939,839
- Minimum sample: 20,083,514 (92-4 line 8, 5,522 × 3,637)
- Median sample: 81,858,912 (92-2 line 3b)
- Maximum sample: 100,817,844 (92-4 line 10b, 27,682 × 3,642)
- ns 3,607–3,642; dt 30–31 µs (92-2) and 61 µs (92-4)
- Every line: mode 0, all 256 levels present, zero share 0.575–0.923,
  255 share 0.0135–0.0641
- Strict v2: OK. Nearest `tr_ood:quickdraw_bitmap_u8` at fdist 0.220
  (d_bf 0.84, c_top3 0.86, not a clone); best_bf 7.05 (`zl.sparse_num`),
  gap_pct 3.76. No redundant series, no sibling clones, no interleave
  warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** run by the judge, ok in 33 s. It proves a bit-exact inverse
  round trip (`p·128` back to the source trace bytes) on every trace of every
  line, and recomputes stats, SHA-256 and manifest totals.
- **Bytes, histogram:** stdlib inspection of lines 92-4/8, 92-2/17b, 92-2/6f
  and 92-4/10b showed a U-shaped histogram, no all-zero traces and no
  duplicate adjacent traces.
- **Bytes, structure:** pixel patches show solid ink blobs with 1–3 px graded
  edges on a zero background, i.e. a resampled 1-bit scan; about 70–78% of
  nonzero pixels are intermediate. Row profiles show reflectors in the top
  10–25% of rows, with probable timing lines and fix-mark columns below.
- **Line 6f:** zero share 0.55–0.60 in every along-track decile. It is the
  same rendering regime with denser speckle, not paper texture.
- **Fill warning (zero, mode share 0.93):** accepted. Zero is blank paper in
  the published raster, not padding or a sentinel.
- **Selection:** re-derived from the local central directories. Selected
  median 81.9 MB vs population median 80.5 MB, and the 9:4 cruise split
  matches the population's 70:29, so there is no small-line bias.
- **Rights:** opened the pinned metadata myself (hash matched). The
  public-domain constraints and the distribution of both SEG-Y archives are
  confirmed. No credentials in the scripts.
- **Novelty:** manifests, registry and ledger grepped by hand for the host,
  DOI, boomer and SEG-Y, because `novelty.py --url` crashes with "Invalid IPv6
  URL" inside the tool. `--type/--instrument/--archive` give 0/0/0. Labelled
  `new_source`: scanned analog media already exist at 8-bit (POES film) and
  16-bit (photographic plates), and seismic reflection exists digitally.
- **Doc nuance (not blocking):**
  - `representation_notes` say "The scans were saved as 8-bit grayscale TIFF",
    and the card describes the values as "ink density".
  - Per the metadata, the capture was 1-bit adaptive black-and-white, and the
    8-bit levels come from Photoshop resampling. The README states this
    correctly.
  - Treat the grey levels as the published anti-aliased raster, not a
    calibrated optical density.
