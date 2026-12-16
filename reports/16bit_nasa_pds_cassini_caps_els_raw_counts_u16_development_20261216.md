# Cassini CAPS ELS uncalibrated electron counts uint16 development

## Outcome

Accepted `nasa_pds_cassini_caps_els_raw_counts_u16` from NASA PDS PPI volume COCAPS_9001 (`CO-E/J/S/SW-CAPS-2-UNCALIBRATED-V1.0`).

These are the raw electron counts of the Cassini Plasma Spectrometer Electron Spectrometer (CAPS ELS) in Saturn orbit. Each count belongs to one energy step and one elevation anode. The instrument compressed the counts onboard from 16 to 8 bits with a semi-logarithmic collapse, and the archive stores them decompressed on the ground, as MSB uint16.

This is the first space-plasma particle-count family at 16 bits. The accepted FAST ESA EES/IES recipes cover the same modality at 8 bits only, with a different instrument and archive. The accepted Cassini recipes (CIRS, VIMS, ISS, RADAR, RPWS) are different instruments and modalities.

## Source and rights

- Source: NASA PDS PPI, `https://pds-ppi.igpp.ucla.edu/data/CO-E_J_S_SW-CAPS-2-UNCALIBRATED-V1.0/DATA/SATURN/`.
- Products: 90 `ELS_<yyyydddhh>_U<n>.DAT` files, each with its detached `.LBL` and its day directory's `ELS_U<n>.FMT`.
- Pinning: each product is pinned in `products.tsv` with its rows, its size (rows × 40) and its full-file MD5. `download.sh` re-checks every MD5 against the label's `MD5_CHECKSUM`.
- Bytes: 661,285,440 bytes of `.DAT`, plus about 1.2 MB of labels, FMT files and documents.
- Selection: products come from `INDEX/INDEX.TAB` (md5 `0584ab8e9324f5c724d7a7a10ce514dc`) by a deterministic one-per-month rule.
- License: CC0-1.0. The NASA Science Data license (science.data.nasa.gov/about/license) puts data from NASA-led missions under CC0 "unless the data file is marked with a restrictive notice or license".
  - Cassini is NASA-led, and the CAPS team is NASA-funded.
  - The volume `AAREADME.TXT` says "The data may be used for research and publication."
  - No label, FMT or catalog carries a restrictive notice.
  - This is the same NASA-policy basis as the accepted Cassini recipes. The ELS sensor hardware was built by UCL/MSSL, but the archived products belong to the NASA investigation.

## Shape and conversion

- Natural record: one 6-hour ELS product. It is a PDS3 fixed-length binary table with 40-byte records.
- Emitted field: `DATA`, bytes 25-40 of each record: 8 × MSB uint16, UNIT COUNTS, the counts in elevation anodes 1-8.
- Conversion: the values are byte-swapped to little-endian. Nothing else changes: no calibration, scaling or remapping.
- Sample layout: `[kept_rows, 8]`, row-major, anode fastest, rows in file order. The 24-byte record header is not emitted.
- Row policy: a row is kept only if `COLLAPSE_FLAG == 3` (sum with in-flight dead-time correction) and none of its 8 items is the FMT `MISSING_CONSTANT` 65535.
  - Rows with other collapse modes are dropped, such as 131 (housekeeping missing), snapshot or average.
  - Fill rows are dropped, including partial elevation-collapse fill.
  - 65504 is `VALID_MAXIMUM`, the top of the lattice. It is a saturated count, not fill, and is kept.
- Telemetry modes set how many energy steps (1-2) and azimuth sectors (1-4) are summed per row. Modes switch within products. The unit and the lattice stay the same, so the mix is recorded per sample in the index rather than split.
- Selection rule (`discover.sh` + `scripts/discover.py`):
  - SATURN directories only.
  - The target is day 15 of each month, with the hour rotating 00/06/12/18.
  - Candidates are ranked by distance from the target. A product must have at least 50,000 rows, at least 95 % COLLAPSE_FLAG 3 rows, matching Content-Length, and pass a liveness probe.
  - The liveness probe replaced one idle 2005-01 product.
  - CAPS was off from 2011-07 to 2012-02, so those months have no product.

## Accepted output

- Source rows: 16,532,136.
  - Kept: 16,489,925.
  - Dropped for COLLAPSE_FLAG ≠ 3: 38,592.
  - Dropped as fill: 3,619.
- Primary samples: 90.
  - U1: 11 products, 2004-05 to 2005-03.
  - U2: 51 products, 2005-04 to 2009-06.
  - U3: 28 products, 2009-07 to 2012-06.
- Primary values: 131,919,400 uint16.
- Primary bytes: 263,838,800.
- Sample size: minimum 406,008 values (`ELS_200628806_U2`), median 979,968, maximum 4,031,992 (`ELS_200504606_U1`).
- Distinct values over the whole output: 256, one lattice.
  - Exact from 0 to 41, then widening steps: …, 2048, 2112, …, 63264, 65504.
  - Values above 255: 7.28 %.
  - 65504 occurs 37 times: 36 in `ELS_200413606_U1` and 1 in `ELS_200725912_U2`.
- Per-sample zero fraction: 0.04 % to 32.2 %. The highest values come from 16-kbps single-sector modes.
- Strict v2: OK.
  - Nearest family: `tr_train:cov_hydrology_dist`, at fdist 0.3695, d_bf 0.52, c_top3 0.65. It is not a clone.
  - Transformer gap: −3.64 %.
  - Top operation: `zl.tokenize_numeric_sorted`.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/nasa_pds_cassini_caps_els_raw_counts_u16` passes with no warnings.
- **Reproducibility:**
  - I ran `bash staging/.../verify.sh` myself: VERIFY OK in 22 s.
  - `verify.py` re-decodes every `.DAT` independently by byte slicing, without importing the build code, and matches the samples byte for byte.
  - `build.py` reads only local `.DAT` files and re-checks their size and MD5.
  - The download log shows all 90 products validated.
- **Bytes:**
  - I spot-checked random rows of one U1, one U2 and one U3 product against the source big-endian records using `struct`.
  - I computed the global value lattice (256 values, the same for U1, U2 and U3) and per-anode statistics.
  - Every product has 0 duplicate (cycle, time, energy, azimuth) headers.
  - Duplicate non-trivial data rows are at most 0.3 % per product.
  - All-zero kept rows are at most 4.9 % per product.
  - Time never steps backwards.
- **Anomaly reviewed:** `ELS_200413606_U1` (Saturn approach, 2004-05) contains repeated near-identical saturated spike rows at the highest energy steps, and 5 % of its rows have zeros on the odd anodes. These are genuine archived early-mission counts in 1 of 90 samples, so they are acceptable.
- **Builder correction:** the builder said the highest per-sample zero fraction was about 8.5 %. The index shows up to 32.2 % (`ELS_200907700_U2`). The figures above use the measured values.
- **Rights:** I opened the NASA license page and read the volume `AAREADME.TXT` and the data set catalog (`CO_CAPS_UNCALIBRATED_DS.CAT`) myself. The catalog documents the semi-log collapse and that the archive holds "raw, decompressed counts". The scripts use no credentials.
- **Novelty:**
  - `novelty.py --url/--terms` crashed on an unrelated malformed URL in the corpus, a tool bug. I re-ran it through a scratch wrapper.
  - It found no CAPS or COCAPS recipe, registry entry or downstream entry.
  - `--type space_plasma_particle_counts` finds only FAST ESA at 8 bits. The instrument line and the archive collection are new.
  - The downstream 16-bit family list has no plasma-count family.
