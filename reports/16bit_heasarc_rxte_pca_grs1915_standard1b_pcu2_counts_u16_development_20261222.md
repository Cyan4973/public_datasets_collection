# RXTE PCA Standard-1b GRS 1915+105 PCU2 counts uint16 development

## Outcome

Accepted `heasarc_rxte_pca_grs1915_standard1b_pcu2_counts_u16`. The recipe keeps one native uint16 series: the RXTE Proportional Counter Array Standard-1b PCU2 light curve (`XTE_SA/XeCntPcu2`, detected xenon events per 0.125 s bin, 1024 bins per 128 s row), from every archived Standard-1b data file of the microquasar GRS 1915+105.

This is the first RXTE material in the corpus at any width. Time-binned high-energy photon counts already exist at 16 bits (`nasa_heasarc_batse_cont_counts_i16`, `fermi_gbm_daily_cspec_nai_channel_counts_u16`), so the novelty is a new source and instrument, not a new modality. The recipe adds single-detector, total-band, 0.125 s X-ray light curves of a strongly non-stationary source (steady states, rho "heartbeat" cycles, limit cycles, dips). Strict v2 measured it as OK. The nearest family is `opendata_bcn_xarxasoroll_laeq_1min_ddb_u16` at fdist 0.2009 (d_bf 5.75%, c_top3 9.99%, gap_pct -2.38 vs 0.13). There were no clone, sibling, fill or interleave warnings.

## Source and rights

- Source: NASA HEASARC RXTE archive over anonymous HTTPS, `https://heasarc.gsfc.nasa.gov/FTP/xte/data/archive/AO<cycle>/P<prnb>/<obsid>/pca/FS46_<start>-<stop>.gz`
- Selection: the HEASARC TAP `xtemaster` query `target_name LIKE 'GRS%1915%'` with status archived returns 1,783 obsids in 47 proposals (cycles 1-15). 1,758 `pca/` directories exist; the other 25 are absent upstream and recorded in `discovery_outcomes.tsv`.
- Files: 2,197 `FS46_*.gz`, 439,264,381 gzip bytes. Each file's URL, size, ETag, Last-Modified, NAXIS2, TSTART/TSTOP, OBJECT, XTE_SA CHECKSUM/DATASUM and gain epoch are pinned in `sources.tsv`. download.sh records each file's SHA-256 in `download_plan.tsv`, and build and verify enforce it.
- Integrity: exact size, gzip CRC, the FITS CHECKSUM of every HDU and a recomputed XTE_SA DATASUM. Five 2008-edited files have stale header CHECKSUMs. They are accepted only when every HDU DATASUM verifies and the whole file matches a SHA-256 pinned in `check_payload.py`.
- License: CC0-1.0 under the NASA SMD data license for NASA-led missions. download.sh fetches the license page on every run and checks the CC0 sentence. RXTE was a NASA GSFC-led mission, and the HEASARC data policy ("HEASARC materials are all available freely for your use") restricts only XMM-Newton, not RXTE.
- Personal data: none. The TAP query does not request PI names.

## Shape and conversion

The natural record is one Standard-1b FS46 file: one contiguous data segment of one observation, typically one orbit, with 1-205 rows of 128 s (source-file median 17 rows). Each file becomes one sample. The build reads `XeCntPcu2` (column 4, row byte offset 4104 in the pinned 41-column, 31,754-byte row layout) as 1024 big-endian int16 per row and adds TZERO 32768, which is exactly the unsigned 16-bit count. It writes the result as little-endian uint16, rows in stored time order. There is no rescaling, clipping, background subtraction or dead-time correction.

Row policy: a 128 s row whose 1024 bins are all 0 or 1 means PCU2 was off, and it is dropped (1,442 of 52,801 rows). A live PCU2 records about 2-4 background counts per bin even with the source Earth-occulted. Files with no live row are skipped (9, `pcu2_off`). No GTI or occultation screening is applied: about 19.4% of kept rows are background-only (~3 counts per bin) and sit inside samples beside source rows. Zeros in rows where PCU2 switched on or off mid-row are kept as recorded (about 0.2% of values).

Excluded: PCU0/1/3/4, which are sibling clones of the same quantity; the RemainingCnt, VpCnt and VLECnt background/veto histograms; the 30 calibration spectra; and all other PCA modes.

## Accepted output

- Pinned source files: 2,197 (1,758 obsids, 47 proposals)
- Files skipped (PCU2 off): 9
- Rows dropped (PCU2 off): 1,442 of 52,801
- Primary samples: 2,188 (1,756 obsids, 47 proposals)
- Primary values: 52,591,616
- Primary bytes: 105,183,232
- Minimum sample: 1,024 values
- Median sample: 16,384 values
- Maximum sample: 209,920 values
- Value range: 0-1,765 counts per bin; 36.3% of values > 255, 0.24% > 1023
- Zero fraction: 1.33%; no sample has a dominant value ≥ 80%
- Samples per PCA gain epoch 2/3/4/5: 5/573/258/1,352
- Hand-off overlaps: 4 consecutive-obsid pairs share one identical 128 s row (4,096 values), and both files are kept

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`, run by me: `verify_ok samples=2188 values=52591616 bytes=105183232 median=16384.0 skipped=9 zero_fraction=0.013274 dominant_ge_80pct=0`. verify.sh has its own FITS reader, re-derives the column offset from TTYPE/TFORM and recomputes every sample byte for byte.
- build.sh / build.py / selftest.py / xte_fits.py contain no network code; the build reads only `.data/downloads/<id>/`.
- Independent decode of 6 random files with my own header walker: DATAMODE Standard1b, TTYPE2-6 = XeCntPcu0..4, TZERO4 32768, TUNIT4 count. PCU2's per-file mean tracks the other live PCUs (e.g. 281.5/284.5/285.0/278.1/270.2) and those PCUs read ~0 when off, which confirms the column identity and offset.
- Value behaviour: bimodal row means (background ~2.5-3.5 vs source 100-1,100 counts per bin). 16 s window variance/mean > 1, as expected from GRS 1915 red noise. A ~48 s quasi-periodic swing of 210-437 counts per bin in 40403-01-05-02 matches heartbeat-class behaviour.
- Time overlaps across all samples, from the index TSTART/TSTOP: only the four declared one-row hand-offs, and I confirmed each overlapping row is byte-identical.
- Rights: read the CC0 sentence in the fetched `nasa_smd_data_license.html`; WebFetch of the HEASARC data policy shows no RXTE restriction.
- Novelty: manifest grep for the RXTE archive host or path and for RXTE/Rossi X-ray gives no hit outside this staging recipe. novelty.py terms (rxte, grs1915, standard1, xecnt) give no recipe, registry or downstream hits, and `--type/--instrument/--archive` gives 0/0/0. `novelty.py --url` crashed on an unrelated malformed corpus URL, so I checked the host manually.
- Documented caveats, judged acceptable: no GTI screening, which is the natural archived segment and matches the accepted unfiltered Swift XRT precedent; most values use 8-11 bits of the native u16; 4:1 download-to-sample ratio, acceptable at ~105 MB kept with no leaner source.
