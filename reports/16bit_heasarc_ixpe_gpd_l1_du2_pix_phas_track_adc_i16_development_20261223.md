# IXPE GPD Level-1 DU2 photoelectron track images (PIX_PHAS) int16 development

## Outcome

Accepted `heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16`. Each sample is the `EVENTS/PIX_PHAS` variable-length heap arrays of the first 3,000 whole triggers of one public IXPE Level-1 detector-unit-2 event file (`ixpe<seg>_det2_evt1_vNN.fits.gz`). These arrays are the zero-suppressed per-pixel ADC amplitudes of the rectangular region of interest (ROI) around each photoelectron track on the Gas Pixel Detector ASIC.

This family is distinct from the accepted `heasarc_ixpe_gpd_l1_event_livetime_pha_i32`:
- that recipe uses DU1 files only and emits int32 LIVETIME
- it never fetches the PIX_PHAS heap
- no source file is shared between the two recipes

The NICER pi/detector pair is the precedent for two recipes from one mission.

## Source and rights

- Source: NASA HEASARC IXPE observation tree, `https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs/<cycle>/<obsdir>/event_l1/`
- Selection: 41 det2 evt1 files, one per observation directory and per target, chosen from 268 directories. Discovery found 54 eligible files; 13 mid-2025+ HEASoft 6.36 files with `PHASCALE=0.688` (rescaled amplitudes) were removed.
- Pins in `sources.tsv`, per file:
  - URL, full gzip size, ETag and Last-Modified
  - NAXIS1/NAXIS2/PCOUNT, table offset, heap start and PIX_PHAS descriptor offset
  - EVENTS CHECKSUM/DATASUM strings
  - decoded-table SHA-256 and sample SHA-256
- Realised prefix bytes: 2,018,048,412. The full files would total several GB and are never fetched.
- License: CC0 1.0. The NASA SMD data license says that data from NASA-led missions, "including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." The HEASARC policy adds: "HEASARC materials are all available freely for your use." IXPE is NASA/MSFC-led (`ORIGIN='MSFC'`) and the headers carry no restrictive notice. Encrypted proprietary `.gpg` files are never used.

## Shape and conversion

- **Natural record.** One observation-segment event file, bounded to its leading 3,000 whole events. Events are never split and never concatenated across files. Precedent: `cxc_chandra_acis_evt1_faint_phas_island_i16`, which groups per-event 3×3 islands by event file.
- **Decode.** All pure stdlib:
  - `zlib.decompressobj(31)` on the byte-range gzip prefix
  - FITS header cards, with the PIX_PHAS offset computed from the TFORM list and the heap start from THEAP or NAXIS1·NAXIS2
  - per-row `>qq` (count, offset) descriptors, then `>{count}h` heap reads
  - byte-swap to little-endian int16
- **Validation.** Fatal in download, build and verify alike:
  - a count that differs from ROI_SIZE or from the ROI rectangle area
  - a heap range outside PCOUNT
  - TZERO/TSCAL/TNULL on PIX_PHAS
  - PHASCALE present and ≠ 1.0, or ZSUPTHR ≠ 18
  - NUM_PIX consistency below 99%
  - degenerate samples: fewer than 50 distinct values, ≥ 98% zeros, or max ≤ 255
  - any pin mismatch
- **Kept as stored.** Zeros are real suppressed pixels. No clipping, scaling or zero-run removal. ROI geometry and STATUS words are not emitted.
- **Bounded download.** `download.sh` checks Content-Length and ETag first. It then fetches 16 MiB HTTP-206 chunks, resumable, with stall-based limits rather than `--max-time`, and sizes each extension from measured compression ratios.

## Accepted output

- One series: `ixpe_gpd_du2_l1_pix_phas_roi_adc_i16`, native int16, little-endian
- 41 samples, 87,113,964 values, 174,227,928 bytes; median 2,141,564 values per sample, range 1,549,084–2,372,628
- Cycles 01/02/03/04 = 12/13/15/1, DATE-OBS 2022-01-29..2025-01-24
- Targets include blazars, Seyferts, X-ray binaries and pulsars, magnetars, SNRs and PWNe, Sgr A clouds, GRB 221009A and one blank-sky pointing
- Per file:
  - zeros 78.4–82.2%, lowest nonzero 18, no negatives
  - max 2,159–7,197
  - 1,048–2,446 distinct values
  - values > 255: 1.11–2.84% (median 1.43%)
- Strict v2: STRONG. Nearest `nasa_pds_lro_crater_pha_events_u16` at fdist 0.535; best_bf 8.58, top op `zl.sparse_num`, gap 0.63%. No redundant series, no siblings, no interleave warnings.
- Fill warning (mode share 0.82): justified. The zeros are the native on-board zero suppression inside the read-out ROI rectangle, not padding.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by me, rc=0, 25 s. It re-decodes all 41 files independently and matches the stored bytes exactly; the pinned hashes and manifest counts also hold.
- **Bytes.** Stdlib inspection of all 41 samples:
  - the threshold edge is exactly 18, with 0 values in 1..17 and 0 negatives
  - the odd share is 0.487–0.490 in every file
  - a rendered 18×12 ROI is a sparse track blob
  - the tail has a broad ASIC saturation hump around 5,500–6,500 ADC, spread over many codes rather than one fill value
  - no duplicate blocks across files
- **Header regime.** I read the headers of every file. 10 cycle-1 files are TLM2FITS 1.11 (`XPPEDMAP=T`, `XPPHASCL=T`, `PHASCALE=1.0`). 31 files are TLM2FITS 1.5–1.9.2 (`XPPEDMAP=F`, no PHASCALE). ZSUPTHR=18, ROIPADD=0 and TRG_THR=201.47 mV in all. The two groups' per-value shares at 18..30 agree to about 0.0003, so they are one regime.
- **Leading events.** TIME, PHA and STATUS2 of the 3,000 kept rows show the start of each segment (about 0.4–6.4 ks) with the unscreened L1 mix. 1ES 1959+650's leading triggers are high-PHA (median 17,175, STATUS2 0x8800), but they keep the same lattice, threshold and value regime. The README discloses that it is undetermined whether calibration-source triggers are present.
- **Rights.** I fetched both license pages and scanned the headers for license or restrictive cards; none were found. No credentials appear in any script.
- **Novelty.** `novelty.py --terms` and `--type/--instrument/--archive` match only the DU1 LIVETIME recipe. The `--url` mode crashed on an unrelated corpus URL (an IPv6 parse error inside the tool), so I grepped manifests instead.
- **Minor, non-blocking.** verify.sh line 136 carries a stale comment ("no pedestal-map subtraction") that contradicts keeping the XPPEDMAP=T files. The check itself enforces only PHASCALE and ZSUPTHR, as documented.
