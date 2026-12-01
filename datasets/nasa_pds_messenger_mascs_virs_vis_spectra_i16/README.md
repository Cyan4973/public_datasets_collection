# MESSENGER MASCS VIRS raw visible-channel spectra of Mercury, int16 DN

Raw detector data numbers from the visible channel of the MESSENGER Mercury
Atmospheric and Surface Composition Spectrometer (MASCS) Visible and Infrared
Spectrograph (VIRS). The channel is a 512-element Si photodiode array grating
spectrograph covering about 300-1050 nm. The data are Mercury-orbit EDR
products from the NASA PDS Geosciences Node volume `MESSMAS_1001` (data set
`MESS-E/V/H-MASCS-2-VIRS-EDR-V1.0`). One sample is one VIS EDR observation
file. Each sample holds pixels 0..361 of every spectrum in the file, rows in
file order, written unchanged as little-endian int16.

## Source layout

- Product: `data/<phase>/mascsYYYYMMDD/virs/virsve_<phase>_<yyddd>_<hhmmss>.dat`
  plus a detached PDS3 `.lbl`. Each product is a fixed-length table of 1102-byte
  rows (`label/virs.fmt`): a 78-byte big-endian header, then `SPECTRUM_DATA`,
  512 x 2-byte `MSB_INTEGER`, zero padded after `END_PIXEL`.
- Header fields used: `INT_TIME` and `PERIOD` (both in units of 50 ms),
  `DARK_FREQ`, the lamp flags, `BINNING`, `START_PIXEL`, `END_PIXEL` and
  `SPECTRUM_NUMBER` (1-based start bytes 41/45/47, 61/63, 65/67/69, 71).

## Selection (scripts/discover.py, recorded in sources.tsv)

- Days: the 1509 `mascsYYYYMMDD` directories under `data/orb`, `ob2`, `ob3`,
  `ob4` and `ob5` cover the whole orbital mission, 2011-03-04..2015-04-30. They
  are sorted by date and every day with `index % 30 == 15` is kept: 50 days
  from 2011-03-25 to 2015-04-07. Some days have no `virs/` directory. The 42
  days that hold qualifying products run from 2011-04-24 to 2015-04-07.
- Products: `virsve_*` files only. The NIR `virsne_*` files are a different
  detector that often saturates, so they are excluded. A product is kept when
  it has at least 50 rows and every row has `BINNING=1`, `START_PIXEL=0`,
  `END_PIXEL=361`, both lamps off and `SPECTRUM_NUMBER` equal to the row
  index, with one `(INT_TIME, PERIOD, DARK_FREQ)` for the whole file. The label
  must show `TARGET_NAME = MERCURY`, `STANDARD_DATA_PRODUCT_ID = VIRSVIS`, a
  `MERCURY ORBIT*` phase and `FILE_RECORDS*1102 ==` file size. Of the 445
  products with at least 50 rows, 38 use another readout configuration (binned
  or windowed). That leaves **407 products** with 183,322 rows.
- Sizes come from the directory listings and MD5s from the volume table
  `index/md5.tab`, looked up by binary search over its fixed 91-byte rows with
  HTTP range requests. The row-header checks used multi-range requests for the
  78-byte headers only.
- Pinned per product in `sources.tsv`: URL, size and MD5 of the `.dat` and
  `.lbl`, rows, INT_TIME, PERIOD, DARK_FREQ and the number of dark rows.

Build-time gates (same rules in build and verify, dropped products listed
with reason in `filtered/<id>/build_summary.json`):

- Invalid-value gate: drop if more than 0.1% of the values are 0 (the EDR
  invalid marker) or the output is constant. Dropped nothing; no 0 or 32767
  value occurs in the output.
- Illumination gate: a non-dark spectrum counts as lit when its mean over the
  362 pixels exceeds the product's median dark-row mean by more than 50 DN. A
  product with fewer than 1% lit spectra is dropped. Such products are
  nightside or off-target passes that hold only dark noise (value range
  138-646 DN, 129-245 distinct values). This dropped **28 products**: 27 with
  0 lit spectra and one with 1 of 214. The gap is clean: the next product up
  has 2.2% lit spectra, and all but 5 of the 379 kept products have more than
  10% (349 have more than 50%).

Realized output: **379 samples, 65,349,688 values, 130,699,376 bytes**,
180,524 rows. By phase: orb 82, ob2 110, ob3 133, ob4 50 and ob5 4 products.
INT_TIME 20 (1 s) covers 130 products and 85,227 rows; INT_TIME 40 (2 s)
covers 249 products and 95,297 rows. DARK_FREQ is 5, 10, 20 or 40. Rows per
product range from 50 to 2,492, median 313. Value range over all samples is
-31,582..23,188.

## Signedness

`virs.fmt` and the EDR SIS (`document/virsedrsis.txt`, column 24) declare
`SPECTRUM_DATA` as `MSB_INTEGER`, i.e. signed. Every other integer column is
`MSB_UNSIGNED_INTEGER`. Stored values sit near -31,200..-26,000. You could
read them as unsigned counts of about 34,300..39,500 with the sign bit set,
but the mission's own EDR-to-CDR pipeline settles the question. In
`document/virs_edr2cdr.txt` on the CDR volume `MESSMAS_2101`, it reads the
spectrum as IDL `intarr` (signed int16), finds saturated pixels with
`virsarr eq 32767` and says "A value of 0 indicates invalid values in the EDR
file". The signed reading is therefore native, and its DN scale runs
continuously from the dark offset through 0 up to the 32767 saturation code,
with no wrap discontinuity. The unsigned reading would have a wrap at 32768.
The recipe keeps the label's int16 unchanged and records, per sample, the
counts of 0 (invalid) and 32767 (saturated) values in the index.

## Dark spectra

The instrument interleaves on-board dark integrations every `DARK_FREQ`
spectra. They are the rows with `(SPECTRUM_NUMBER + 1) % DARK_FREQ == 0`; in
probed files they show a flat spectrum about 100-200 DN wide at the detector
offset. No header flag marks them. They belong to the native observation
record, so they stay in the sample. Their count is pinned per product
(6,650 of the 180,524 kept rows, 3.7%) and reported as `dark_rows` in the
index, together with `dark_level_dn`, the median dark-row mean.

## Homogeneity notes

- One detector (VIS Si array), one product type (EDR), one readout
  configuration (unbinned, pixels 0..361) and one target and mission
  phase (Mercury orbit).
- Both integration times are kept. The DN offset and quantization are
  identical. Signal above dark scales with integration time, but it varies
  more with incidence angle and latitude: a probed 2 s equatorial file spans
  4,500 DN while a 1 s high-latitude file spans 300 DN. Per-file medians of
  the 1 s and 2 s groups (median value -30,971 vs -30,226 DN, 99th percentile
  -29,451 vs -27,318 DN) overlap, so both are kept. The index carries
  `int_time_50ms`.
- The dark level follows detector temperature (`TEMP_1`, copied to the
  index as `temp_1_median_c`) smoothly and steeply. It is about -31,450 DN at
  8 C, -31,070 DN at the median 18 C, -29,000 DN at 27 C and -25,000 DN at
  40 C, and it climbs fast above that: -4,000 DN at 46 C, and +8,000 to
  +14,300 DN at 49-50 C. These are the hottest passes, nearly all on
  2012-08-20 (`ob2_12233`, near perihelion). Most products sit at
  -31,500..-29,000 DN. 15 products (3,749 rows, 2.1%) have a dark level above
  -20,000 DN, and 4 have all values above 0. They are the same quantity, raw
  VIS DN in the same readout, with a larger thermal dark current. The
  continuous temperature dependence shows this is not a separate mode, so
  they are kept and flagged by `dark_level_dn`/`temp_1_median_c`. Even there,
  the signed reading stays continuous (dark below, signal above), with no
  wrap.

## Scripts

- `discover.sh` -> `scripts/discover.py` is metadata only, already run, and
  not needed for a rebuild. It wrote `sources.tsv`.
- `download.sh` fetches all 407 pinned `.dat`/`.lbl` pairs plus `virs.fmt`, 202,819,363
  bytes, resumable, 4 in parallel. It checks pinned sizes and md5.tab MD5s,
  then runs `scripts/virs.py check`: FMT column layout, labels, per-row readout
  configuration and the timing/dark pins.
- `build.sh` -> `scripts/virs.py build` uses local files only. It writes
  `samples/<id>/virs_vis_edr_observation_dn_i16/NNNN_virsve_<...>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`. The
  index rows also carry product ID, start time, phase, rows, timing, dark
  rows, `dark_level_dn`, `lit_spectra`, `temp_1_median_c`, min, max, zero and
  saturation counts, and sha256.
- `verify.sh` -> `scripts/verify_virs.py` is an independent decoder
  (`int.from_bytes` headers, `array('h')` + byteswap). It re-checks MD5s,
  labels, FMT and readout configuration, re-derives the invalid-value and
  illumination gates (exact rational dark-level arithmetic) and the
  `dark_level_dn`/`lit_spectra`/`temp_1_median_c` index fields,
  byte-compares every sample, and checks index fields, the directory listing,
  the dropped set and the manifest totals. It rejects degenerate samples
  (< 200 distinct values or < 200 DN range) and duplicates.

## License

NASA Science Mission Directorate open-data policy for NASA mission data
archived in the PDS. There is no explicit CC/PD text on the volume and no
stated restriction. This is the same basis as the accepted
`nasa_pds_messenger_grs_hpge_gamma_spectra_u16`. See `manifest.toml`.
