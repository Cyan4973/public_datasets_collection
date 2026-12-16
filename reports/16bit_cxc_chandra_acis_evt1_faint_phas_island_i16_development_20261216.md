# Chandra ACIS Level-1 FAINT event-island pulse heights int16 development

## Outcome

Accepted `cxc_chandra_acis_evt1_faint_phas_island_i16`. The source is the public Chandra Data Archive tree (`cxc.cfa.harvard.edu/cdaftp/byobsid/<d>/<obsid>/secondary/`).

Each sample is the complete `phas` column of one ObsID's unfiltered ACIS Level-1 event file. For every event detected on board, the column holds the 3x3 island of bias-subtracted CCD pixel pulse heights (ADU). Events include X-ray photons, cosmic rays and particle background.

This family is distinct from the accepted `cxc_chandra_acis_aspect_solution_pointing_f64`. That recipe uses the same archive tree but a different product (`pcadf*_asol1`) and a different quantity (f64 RA/Dec/Roll pointing).

No local or downstream family stores per-event multi-pixel CCD islands. The nearest families store one scalar per event: NICER PI i16, LRO CRaTER PHA u16, MESSENGER NS pulse heights u16, ROSAT PSPC PHA u8 and FUSE PHA u8.

## Source and rights

- Source: CXC cdaftp `acisf<obsid>_<obi>N<ver>_evt1.fits.gz`, 48 pinned files.
- Selection: HEASARC `chanmaster` TAP query.
  - Filters: archived, ACIS-S/ACIS-I, GRATING NONE, non-CAL, 8–12 ks; 3,391 rows.
  - Rows visited in strided order (stride 24), keeping one ObsID per proposal.
  - Header checks: TIMED, FAINT, `phas` 9I (3,3), SUM_2X2 0, CYCLE P.
  - Stopped at the 0.9 GB budget.
  - Outcome: 329 visited. Rejected 226 VFAINT, 1 continuous-clocking, 14 on size and 39 same-proposal; kept 48.
- Compressed bytes: 886,241,440.
- Pinned per file: size, Last-Modified, ETag, NAXIS2, EVENTS DATASUM and SHA-256. The archive publishes no digests, so the SHA-256 values come from the first realized download, after every other check had passed.
- License: CC0-1.0 under the NASA Science Mission Directorate data policy (https://science.data.nasa.gov/about/license): data from a NASA-led mission "including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero … There are no restrictions on the usage of these data". The evt1 headers carry no restrictive notice. Access is anonymous HTTPS.

## Shape and conversion

One natural record is one ObsID's evt1 EVENTS table. The conversion:

1. gzip-decode and walk the 2880-byte FITS header blocks to `EXTNAME=EVENTS`.
2. Compute the `phas` byte offset from the TFORM codes (40 of 82 bytes).
3. Unpack `>9h` per row and write little-endian int16 in stored TDIM order, with the centre pixel at index 4.

The values are native FITS `I`: no TSCAL, TZERO or TNULL, and no clipping, re-biasing or reordering. Every row is kept, whatever its grade, status, CCD, energy or time.

The scalar `pha`, `pi`, `energy`, `grade`, coordinates and `status` columns are derived from the island or are bookkeeping, and are not emitted.

The 3x3 island is one quantity, pixel pulse height, stored as a single FITS image cell. It is kept intact rather than split by position.

Front- and back-illuminated chips coexist within files, and 10 files use subarray readout. Both are native to the product and leave the format and the ADU scale unchanged.

## Accepted output

- Primary samples: 48 (48 ObsIDs, 48 proposals, DATE-OBS 1999-10-19 .. 2025-03-21)
- Events: 18,113,676
- Primary values: 163,023,084 int16
- Primary bytes: 326,046,168
- Smallest sample: 22,338 events (201,042 values)
- Median sample: 3,671,712 values
- Largest sample: 692,680 events (6,234,120 values)
- Value range across files: -3,728 .. +3,769 (TLMIN/TLMAX -4096/4095)
- Centre pixel is the island maximum in 0.9997–1.0000 of events per file
- Strict v2: STRONG
  - best_bf 2.09, top op `zl.tokenize_numeric_sorted`
  - gap_pct -14.25
  - nearest fdist 0.268 (`aind_bci_2p_scanimage_trials_i16`)
  - mode share 0.108
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed, with byte-exact re-decode of all 48 files by an independent struct reader. It also checks the SHA-256, DATASUM, NAXIS2, OBS_ID and regime keywords, index min/max from the stored int16, duplicates, stray files and the manifest counts.
- **Build:** `build.sh` reads only local files; grep found no network calls in build or verify. The build log shows the selftest negatives followed by "selftest ok".
- **Bytes**, read from all 48 samples with `array('h')`:
  - **Island structure:**
    - Centre medians are 70–1,371 ADU.
    - Neighbour medians are 2–19.
    - Positions 1 and 7 have higher medians, from column charge trailing.
  - **Extremes:**
    - Saturated values (≥ 3,000) occur almost only at the centre.
    - Ceilings of 3,769, 3,269, 3,019 or 2,749 depend on the SI mode.
    - Values below -1,000 (0–0.2%) occur only at neighbour positions, consistent with bad-bias pixels flagged at 4095.
  - **Variety:**
    - Files hold 2,839–5,320 distinct values.
    - The largest single-value share is 0.111.
    - No island repeats more than twice in 200k events.
    - zlib-9 compresses 1.67–2.04x and xz 1.91–2.41x.
  - **Distinct observations:** all 48 objects are different targets.
- **Rights:** I opened the NASA SMD license page. Header scans of ObsIDs 97 and 30283 show no restrictive, proprietary or copyright cards. PI names stay in headers and are not emitted.
- **Novelty:** `novelty.py --url` crashed with "Invalid IPv6 URL" on a bracketed URL in another recipe's manifest; that tool bug should be fixed separately. Manual grep of `datasets/`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` found only the aspect-solution recipe on cdaftp. `--terms`, `--type`, `--instrument`, `--archive` and `--vocabulary` found no event-island family, locally or downstream.
