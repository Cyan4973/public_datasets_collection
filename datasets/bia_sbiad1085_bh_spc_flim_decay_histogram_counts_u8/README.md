# bia_sbiad1085_bh_spc_flim_decay_histogram_counts_u8

Raw Becker & Hickl TCSPC FLIM decay-histogram photon counts from BioImage Archive
**S-BIAD1085** (Wetzker, Froschauer, Massino, Reinhardt; TU Dresden; CC BY 4.0,
DOI 10.6019/S-BIAD1085): two-photon NAD(P)H autofluorescence lifetime imaging of
*Drosophila melanogaster* sperm in vivo, inside intact male seminal vesicles and
female seminal receptacles.

## What is collected

Each sample is one complete **512 x 512 pixel x 256 micro-time-bin photon-count
cube**: for every scan pixel, the 256-bin histogram of photon arrival times after
the excitation pulse (50.03 ns TAC range, ~0.195 ns per bin). The cube is data
block 0 of one raw `.sdt` acquisition, in stored order (pixel-major, time bin
fastest). Values are small integer counts: 45-91% zeros per cube (median ~62%),
per-cube maxima 62-226, and a decay peak at micro-time bin 29-30 followed by a
multi-exponential tail. They are emitted as uint8. The
software stores them as uint16, but each emitted cube is asserted to have no count
above 255, so the narrowing is lossless. A file with a larger count is dropped
whole, never clipped.

- Series `spc160_nadh_decay_histogram_counts_u8`: 14 samples realized (none
  dropped), each 67,108,864 values (939,524,096 bytes in total).
- Natural record: one raw FLIM acquisition (`.sdt`) / its block 0.

## Regime and selection

- Population: `sperm_FLIM/in_vivo/NADH/1_raw/*.sdt` files with `magn = low` in
  the pinned `submission-file.json` (166 of the 311 in-vivo NADH raw files). The
  145 high-magnification files are excluded so the spatial sampling stays
  uniform. FAD files (a different fluorophore at 900 nm excitation) and in-vitro
  files are excluded too.
- `discover.sh` probes a 64 KiB header prefix of all 166 files. It keeps the files
  that share SP_MODE 13, SP_ADC_RE 256, SP_IMG 512x512, SP_TAC_R 5.0033574e-08,
  SP_TAC_G 4, SP_COL_T 2 s, 2 data blocks of 134,217,728 bytes, block type 0x1069
  (zipped), and measurement description 0 = SPC-160 in mode 13. 154 files
  conform. The rejected ones are `nadh_sdt_a101` (the upstream file starts with
  zero bytes, same ETag on every read), 3 files with 4 data blocks, and 8 files
  with a 15 s collection time, which would change the count scale. Every other
  `#SP` key is identical across the 154. All come from the same two SPC-160
  modules and were acquired between 2018-05-15 and 2018-06-14.
- 14 files evenly spaced over the 154 in sorted path order (index
  `(2i+1)*154//28`) → `scripts/selection.tsv`: 12 male seminal vesicles (mated
  and unmated, 0-30 days post mating) and 2 female seminal receptacles.
  Range download: 275,589,687 bytes. The whole files total 449,699,427 bytes.
- **Only block 0 is used.** The two measurement-description blocks name two
  SPC-160 modules (serials 3G0033 and 3G0035). Block 0 belongs to module 0, block
  1 to module 1, a second detector channel. Block 1 counts exceed the uint8 range
  (max 569 in a partial read of `nadh_sdt_a1`), and block 1 would be a sibling
  channel of the same scan, so it is never fetched.

## Scripts

- `download.sh`: fetches the study JSON (license check) and the SHA-256-pinned
  file list. For each selected file it fetches the byte prefix `[0, block0_end)`
  in 8 MiB chunks, checking HTTP 206, the exact Content-Range and pinned total
  size, and rejecting zero-filled bodies. Each finished prefix is validated: the
  regime is re-checked, the PK member offset, size and CRC32 are pinned, and a raw
  inflate must produce 134,217,728 bytes with a matching CRC32. The EBI FTP front
  end often answers 503, so all transfers are sequential and retried with backoff.
- `build.sh` → `scripts/build_samples.py` (parser `scripts/sdt_layout.py`):
  inflates block 0, asserts every high byte is zero, writes the low bytes, and
  writes `samples.jsonl` plus `filtered/.../ingest_stats.json` (per-file zero
  share, top-value share, max, photon total, decay peak bin).
- `verify.sh` → `scripts/verify_samples.py`: has its own fixed-offset `.sdt`
  parser and streamed inflate. It byte-compares every sample, re-applies the drop
  policy, checks for a TCSPC decay shape (a peak in bins 16-160 at least 3x the
  pre-edge and late levels), and checks the manifest totals.
- `discover.sh` documents the selection and is not needed for download, build or
  verify.

Pure standard-library Python; curl for all network I/O.

## Realized build (2026-12-23)

| file | organ | max | zero share | photons |
|---|---|---|---|---|
| a104 | seminal vesicle | 62 | 0.860 | 22.3 M |
| a114 | seminal vesicle | 79 | 0.874 | 25.5 M |
| a125 | seminal vesicle | 73 | 0.610 | 82.9 M |
| a135 | seminal vesicle | 126 | 0.533 | 109.2 M |
| a145 | seminal vesicle | 81 | 0.451 | 128.6 M |
| a17 | seminal vesicle | 73 | 0.598 | 62.4 M |
| a27 | seminal vesicle | 150 | 0.755 | 46.7 M |
| a297 | seminal vesicle | 225 | 0.549 | 85.5 M |
| a35 | seminal vesicle | 122 | 0.912 | 9.0 M |
| a46 | seminal receptacle | 97 | 0.837 | 20.5 M |
| a57 | seminal vesicle | 92 | 0.653 | 59.8 M |
| a68 | seminal vesicle | 72 | 0.627 | 72.3 M |
| a83 | seminal receptacle | 226 | 0.590 | 107.3 M |
| a94 | seminal vesicle | 88 | 0.601 | 69.0 M |

No file exceeded 255 or hit the empty-cube rule. Downloaded 276,398,419 bytes.

## Caveats

- Strict v2 / zlsim gate on the built samples: verdict OK, no redundant series,
  no sibling clones. Nearest by features: `tr_train:power_laundry` (fdist 0.231,
  d_bf 1.10). Nearest local photon-count family: MIBI-TOF ion counts u8 (fdist
  0.363, d_bf 0.65). The closest best-ratio match is mp3 long-block scalefactors
  u8 (d_bf 0.041), but its fdist of 0.43 is far apart. Own best ratio 4.43
  (top op `zl.sparse_num`).
- The fill warning fires (mode share 0.92 over the feature windows). This is the
  natural sparsity of per-pixel TCSPC histograms (dim pixels and dark background).
  Zero shares are recorded per file in the index.
- `anonym_fly_id` is copied verbatim from the deposit. One deposited value has a
  trailing space (`"a17 "`).
- `discover.sh` regenerates `selection.tsv` with `range_sha256 = -`. If it is
  rerun, re-pin the hashes from `$DATA_DIR/downloads/<id>/sdt/*.sha256`.
