# Mars 2020 PIXL micro-XRF per-PMC spectra, detector A (uint16)

Raw energy-dispersive X-ray fluorescence (XRF) spectra from the Mars 2020
Perseverance rover's PIXL instrument (Planetary Instrument for X-ray
Lithochemistry), from the PDS4 bundle `urn:nasa:pds:mars2020_pixl`,
collection `data_raw_spectroscopy`, served by the PDS Geosciences Node.

PIXL rasters a focused X-ray beam over a rock, abrasion patch or regolith
target. At each motion-counter position (PMC), two silicon drift detectors
each record a 4096-channel photon-count histogram. The ENA EDR product of a
scan (label table "PIXL HISTOGRAM NORMAL A SPREADSHEET") holds one CSV row per
PMC for detector A: 15 status columns (SCLK, PMC, live_time, event counters...)
followed by `channel_1..channel_4096`.

## Output

- Series `pixl_ena_pmc_xrf_histogram_u16` (primary): one sample per PMC row,
  4096 little-endian uint16 counts (8192 bytes), channel order unchanged.
- Realized: 30 products pinned, 38,204 PMC rows, 38,023 spectra from 28
  products, 311,484,416 bytes. No product is rejected. 181 rows are dropped
  as dark / X-ray-tube-off readings (see below).
- Index rows carry `source_product`, `sol`, `row`, `sclk`, `pmc`,
  `live_time_s`, `min`, `max` and `zero_fraction` as metadata. They are not
  a series and do not count toward floors.
- About half of all channel values are zero. They are physical zero counts:
  channels below the detector's low-energy threshold, and the high-energy
  tail above the tube excitation. They are not fill; the EDR defines no fill
  value for HISTOGRAM.

## Selection

`discover.sh` (metadata only) reads the 259 `sol_NNNNN/` directory listings.
Real file names carry version suffixes (`___J01`, `___J02`, `___J03`) that the
collection inventory omits. It also reads the bundle MD5 manifest
`urn-nasa-pds-mars2020_pixl.md5`. All 247 ENA products exist in exactly one
version each. Sorted by file name (sol, then SCLK), 30 products are taken at
index `floor((i + 0.5) * 247 / 30)`, with no content inspection. This gives
sols 138-1846. Products range from 1 PMC (60 KB) to 3,333 PMCs (30 MB);
`sources.tsv` pins the URL, size and MD5 of every CSV and label.

Excluded products: ENB (detector B, kept out for single-detector
homogeneity), EBA/EBB (bulk sums, which exceed 65535), EMA/EMB (max-value
spectra), EPN, EDA/EDB/EPD, and all ancillary and processed collections.

## Conversion and policy

- Columns `channel_1..channel_4096` are located by header name. They are
  cross-checked against the label: either a `HISTOGRAM_group` of 4096 ×
  `ASCII_Integer`, or (older labels) 4096 individual `channel_N` fields.
  The header length must equal the label `offset`, and the row count must
  equal the label `records`.
- Each decimal count is written as uint16 unchanged.
- If any channel value in a product is not a non-negative ASCII integer
  ≤ 65535, the whole product is rejected and logged in
  `filtered/<id>/build_summary.json`. Nothing is clipped.
- A PMC row whose 4096 channels are all equal, or sum to fewer than 100
  counts, is dropped and logged. The 100-count rule removes exactly the 181
  rows of products `PS__0439_*` (1 PMC) and `PS__0905_*` (180 PMCs). These
  are dark / X-ray-tube-off readings: 31-35 detector events in ~53 s of live
  time, 19-43 histogram counts, ~99.2% zero channels. The lowest kept
  spectrum has 188 counts, and the median is ~100,000.
- `verify.sh` does not import the build module. It uses a regex label check
  and a `bytes.split` / `struct` decode to re-derive every sample, then
  byte-compares the samples and checks the index, the directory listing, the
  rejected/dropped sets and the manifest totals. It also rejects degenerate
  output.

## Scripts

- `download.sh`: 30 CSV + 30 XML, 352,998,604 bytes. Downloads are resumable
  (`curl -C -`, stall-based abort). Each file is checked for size and MD5,
  then each pair is validated semantically (`scripts/pixl.py check`).
- `build.sh`: `scripts/pixl.py build`.
- `verify.sh`: `scripts/verify_pixl.py`.
- `discover.sh`: how `sources.tsv` was produced. It is not part of the
  download, build or verify path.

## License

NASA PDS public data under the NASA Science Mission Directorate scientific
information policy
(<https://science.nasa.gov/researchers/science-data/science-information-policy/>):
"It is Science Mission Directorate (SMD) policy, consistent with NASA and
Federal policies, that information produced from SMD-funded scientific
research activities be made publicly available." The bundle carries no
explicit CC/PD text; rights rest on this policy, as for the accepted
`nasa_pds_msl_chemcam_libs_edr_spectra_u16`.

Citation: Allwood, A. C.; Hurowitz, J. A. (2021). Mars 2020 PIXL Raw and
Processed Data Bundle, NASA PDS, doi:10.17189/1522645.
