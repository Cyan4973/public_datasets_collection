# CXIDB 185 EuXFEL AGIPD-1M raw analog ADC uint16 development

## Outcome

Accepted `cxidb_185_euxfel_agipd1m_raw_analog_adc_u16`. The recipe collects raw, uncorrected frames from the European XFEL AGIPD-1M adaptive-gain integrating pixel detector. They come from the multi-million-image lysozyme serial femtosecond crystallography deposition of Kirkwood et al. (Sci. Data 9, 161, 2022), CXIDB entry 185.

This family is distinct from the accepted `cxidb_13_lcls_amo_pnccd_spi_frames_i16`, which holds dark-subtracted pnCCD frames near zero from LCLS. It is also distinct from the accepted crystallography frames (ADSC Q315 u16, MicroED u16, Pilatus i32). Here the material is the pre-calibration analog ADC output of an adaptive-gain detector. Its per-pixel, per-memory-cell pedestal fixed pattern is still present, with the photon signal and gain-switched pixels on top.

Novelty kind: `new_quantity`. The card's `new_modality` was an overclaim, because X-ray diffraction detector frames already exist at 16 bits.

## Source and rights

- Source: https://cxidb.org/id-185.html → `https://cxidb.org/data/185/raw/r<NNNN>/RAW-R<NNNN>-AGIPD<MM>-S<SSSSS>.h5`
- Upstream files used: 144 AGIPD module files, 23,165,582,719–23,627,015,135 bytes each. Content-Length is pinned in `scripts/pins.tsv`.
- Only byte ranges are fetched: 774 SHA-256-pinned meta ranges (HDF5 header, B-tree nodes, cellId/trainId/pulseId chunks; 22,730,784 bytes) and 1,152 analog-plane ranges of 131,072 bytes each. Total realized download: 174,596,738 bytes.
- License: CC0-1.0. The entry page states "Licensed under the CC0 Public Domain Dedication Waiver. Please give proper credit via citations according to established scientific practice." Its JSON-LD carries `"license" : "http://creativecommons.org/about/cc0"`. Both strings are checked by download.sh and build.sh.
- Excluded: DA01/DA03/MCTRL aggregator files, `proc/` CORR files (calibrated floats), and CXIDB 80 (2017 AGIPD, a different calibration era).

## Shape and conversion

Each natural record is one AGIPD module frame for one pulse/storage cell. The sample is plane 0 (analog) of `/INSTRUMENT/SPB_DET_AGIPD1M-1/DET/<m>CH0:xtdf/image/data[i]`: 512×128 little-endian uint16, 131,072 bytes, copied unchanged with no correction, masking or flipping. EuXFEL's EXtra-data documentation confirms that index 0 is the data part ("2 entries on the first dimension, for data & gain information, so roi=np.s_[0] will select only the data part of each frame"). The digital gain plane is never fetched, so the recipe has a single homogeneous series.

Selection follows a fixed rule (`discover_pins.py:select`): one sequence file per (run, module), and one 32-frame chunk per file, rotated over the 11 cell blocks and the train position. From that chunk it takes 8 frames, 4 cells apart.

Build path: h5lite (byte-identical copy of `datasets/noaa_cdr_seaice_conc_nh_daily_u8/scripts/h5lite.py`) runs over a sparse `RangeView` that raises on any byte not fetched. It resolves the image datasets and descends the v1 B-trees to each pinned chunk, then cross-checks the chunk address, frame offset, cellId, trainId and pulseId against the pins.

Verify path: no h5lite. It reads TREE leaf entries straight from the meta bytes, byte-compares every sample with its fetched range, and re-applies the frame rules:
- at most 16,383;
- at least 256 distinct values;
- modal fraction at most 0.5;
- mean between 1,000 and 12,000;
- no duplicate frame and no repeated (module, train, cell).

It also checks the index, the 9×16×8 scope and the manifest totals. Build and verify both run a synthetic HDF5 self-test first (odd chunk addresses, two-level B-tree, rejection cases).

## Accepted output

- Series: `agipd_analog_adc_u16` (primary, native_numeric, uint16 LE)
- Samples: 1,152 (9 runs × 16 modules × 8 frames). They span 144 trains and all 352 storage cells.
- Values per sample: 65,536 (512×128), so the median is also 65,536.
- Primary values: 75,497,472
- Primary bytes: 150,994,944
- Global value range: 900–14,997 ADU
- Per-frame mean: 4,654–7,009 ADU (median 4,999)
- Per-frame distinct values: 1,555–6,657 (median 1,887)
- Aggregate decoded SHA-256 (samples concatenated in sample_path order): `e184cf2ae883a7ed73a234fcb569fec05978fed11702c9d2d2be4aabbc470b96`
- Strict v2 (driver): OK. Nearest family is tr_ood `ign_lidarhd_intensity_u16` (fdist 0.218, d_bf 0.103, c_top3 0.105). best_bf 1.576, production gap −0.53%, mode_share 0.0037. No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py staging/cxidb_185_euxfel_agipd1m_raw_analog_adc_u16`: PASS with no warnings (values 75,497,472, bytes 150,994,944, samples 1,152, median 65,536).
- `bash verify.sh` (my own run): the self-test passed and verify_frames.py reported verified_samples=1152, distinct_cells=352, min 900, max 14,997.
- build.sh and verify.sh use only local files. Network access (curl) exists only in download.sh and in the author-time discover_pins.py. h5lite.py is a verbatim copy, confirmed with `cmp`. No credentials appear anywhere.
- Byte inspection with `struct`:
  - All values are within 14 bits.
  - A typical frame sits on a 4,000–5,500 ADU pedestal: about 25 high-byte values, all 256 low-byte values, and a mean neighbour |delta| of about 220 ADU.
  - Frames with heavy scattering spread smoothly up to about 10,000 ADU, which fits analog signal and not digital gain codes.
  - Frames 4 cells apart in the same file differ by 18–1,700 ADU MAD; across runs or modules the difference is 270–440 ADU.
  - Exactly-equal pixel fraction is at most 1.3%, and all 1,152 SHA-256s are unique.
  - Per-run statistics are uniform.
  - pulseId equals 4 × cellId throughout.
- Rights: I rendered the downloaded entry page. The CC0 sentence and the JSON-LD apply to the entry, which links `raw/`. The "All rights reserved" line is the site footer.
- Novelty:
  - `novelty.py --terms` matches only cxidb_13 and the LCLS CXS f64.
  - `--type/--instrument/--archive` returns 0/0/0.
  - `--url` crashes on an unrelated recipe URL (a tool bug), so I grepped by hand: only cxidb_13 uses cxidb.org.
  - The registry and ledger have no AGIPD, EuXFEL or CXIDB 185 rows.
  - The nearest existing modality (spot_diffraction, pnCCD) motivated the downgrade to `new_quantity`.
- Logs: the download recorded 1,926 range files with zero retries or rejects, and the build summary matches the manifest totals.
