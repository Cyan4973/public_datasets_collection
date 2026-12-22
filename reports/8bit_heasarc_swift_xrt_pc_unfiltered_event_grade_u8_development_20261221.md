# Swift XRT PC unfiltered event GRADE uint8 development

## Outcome

Accepted `heasarc_swift_xrt_pc_unfiltered_event_grade_u8`. Each sample is the per-event CCD split-pattern grade (`EVENTS/GRADE`, Swift XRT PC grade 0-32 from `xrtpcgrade`) of one Swift X-Ray Telescope photon-counting, window-3, pointed, **unfiltered** (Level-1) event file, in stored time order. The column is stored as native big-endian `1I` and narrowed losslessly to uint8.

This family is distinct from the accepted `heasarc_swift_xrt_pc_cleaned_event_frame_time_f64`:

| | this recipe | cleaned TIME recipe |
|---|---|---|
| product | unscreened `_uf` | screened `_cl` |
| era | 2016_06, PROCVER 3.17.04 | 2025, PROCVER 3.20.02 |
| column | GRADE | TIME |
| width | 8-bit | 64-bit |

The two recipes share no file. No CCD split-pattern or grade family exists locally or downstream at any width. The only earlier attempt, XMM EPIC-pn PATTERN, was rejected on license, and its retry condition points to Swift XRT GRADE.

## Source and rights

- Source: HEASARC Swift archive, `https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs/2016_06/<obsid>/xrt/event/sw<obsid>xpcw3po_uf.evt.gz`
- Files: 1,142, total 1,874,529,421 gzip bytes. The largest is 139,601,362 bytes.
- Pins per file in `sources.tsv`: size, ETag, Last-Modified, NAXIS1/NAXIS2, EVENTS data offset, GRADE offset, TSTART/TSTOP, PROCVER, CALDBVER, and the EVENTS CHECKSUM/DATASUM.
- Integrity: HEASARC publishes no MD5 list. `download.sh` checks the gzip CRC, the FITS CHECKSUM of every HDU and a recomputed DATASUM, then records a SHA-256 per file. Build and verify enforce those SHA-256s.
- License: CC0 1.0 under the NASA SMD data license. The license page says: "data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
- Swift is a NASA MIDEX mission managed by GSFC, and the headers carry no restrictive keyword.
- `download.sh` re-checks the license sentence on every run.

## Shape and conversion

- Natural record: one observation segment's PC w3 unfiltered event file. The sample is the complete GRADE column in table (time) order.
- Selection: all 1,940 obsids of `obs/2016_06` were examined, with every outcome recorded in `discovery_outcomes.tsv`:
  - 1,142 selected
  - 429 below 1,000 events
  - 347 with no PC w3 uf file
  - 21 with no `xrt/event` directory
  - 1 regime skip: 00085863007, a 15-column layout without PHASO or `xrtpcgrade` records
- Conversion steps:
  1. gzip-decode the file.
  2. Walk the FITS HDUs to `EXTNAME=EVENTS`.
  3. Compute the GRADE offset from TTYPE/TFORM. The widths must sum to NAXIS1=75, and the offset comes out at 51 in every file.
  4. Read each big-endian int16 and assert 0..32. An out-of-range value is fatal and is never clipped.
  5. Write each value as uint8.
- Regime pins:
  - PROCVER 3.17.04 in both the primary and EVENTS headers, and a single CALDBVER `b20090130_u20111031_x20150721_m20160504`
  - `DSVAL1='0:32'` with no DSTYP2
  - last `xrtpcgrade` run: split=40, gradefile=thrfile=CALDB, ascagrade=no
  - one 16-column layout, TIMEDEL 2.5073

## Accepted output

- Primary samples: 1,142 (499 distinct targets, DATE-OBS 2016-06-01 to 2016-06-30)
- Primary values = primary bytes: 54,672,724
- Minimum sample: 1,000 values
- Median sample: 14,514 values. The README's "14,632" is the upper-middle element.
- Maximum sample: 3,961,006 values (00701503001)
- Pooled grade shares: 0 72.84%, 32 13.64%, 1 3.86%, 3 2.08%, 2 0.87%, 4 0.94%, 26-31 0.58-0.90% each, 5-25 at or below 0.13% each
- Per-file grade-0 share: p10 0.684, median 0.802, p90 0.894. Median H0 is 1.17 bits.
- Fill warning: grade 0 is at least 80% of events in 576 files. Grade 0 is the single-pixel X-ray event, the dominant outcome in photon counting, so this is a real measured class and not a sentinel.
- Strict v2: STRONG. Nearest family is `tr_ood:meped_tel90_p6_codes_u8` at fdist 0.464 (d_bf 0.38, c_top3 0.55). Own best_bf is 5.82 (top op `zl.fse`) and the gap is -0.83%.
- Aggregate SHA-256 of the samples concatenated in index order: `8365f214cbc8c57c19f5c049db8f2d1eb269ac4f9d5f579d031988ee3fb5148d`

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed: 1,142 samples, 54,672,724 values, one CALDBVER.
- **Build is local only:** the build path makes no network calls and no script holds credentials.
- **Independent decode:** I wrote my own FITS card reader and decoded 8 files spanning the size range (1,000 to 3,961,006 events). The stored `.bin` files were byte-identical in every case.
  - The GRADE upper byte is always 0 and values stay within 0..32.
  - TIME is non-decreasing, so samples are in time order.
  - Every grade-0 event has all 8 neighbour PHAS values below the 40 DN split threshold, so the column is the genuine `xrtpcgrade` output.
- **Natural variation:** grade 0 is the mode in 1,132 files. The 10 files where grade 32 is the mode are bright or piled-up segments from the same pipeline.
- **No duplicates:** neither histograms nor sample SHA-256s repeat.
- **Rights:** I read the license sentence in the downloaded evidence page. Scans of sampled headers found no LICENSE, RIGHTS, COPYRIGHT or PROPRIETARY keyword.
- **Novelty:**
  - `novelty.py` URL, terms, type, instrument and archive queries found only the accepted `_cl` TIME f64 sibling, which shares no file.
  - Precedent for separate families from one event product line: NICER detector u8 and NICER PI i16 are both accepted.
  - The tool needed a local wrapper because another recipe's URL fails to parse inside it. That is a tooling issue and not about this candidate.
- **Volume:** the 34:1 extraction ratio is acceptable. The kept primary is 54.7 MB, HEASARC offers no column projection, and the `_cl` product drops grades 13-32.
