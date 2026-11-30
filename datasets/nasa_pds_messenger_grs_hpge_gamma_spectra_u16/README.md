# MESSENGER GRS raw HPGe gamma-ray spectra, 3600 s accumulations, uint16

Raw 16384-channel pulse-height spectra from the cryocooled high-purity
germanium (HPGe) detector of the MESSENGER Gamma-Ray Spectrometer in Mercury
orbit, from the NASA PDS Geosciences Node volume `MESSGRS_1001`
(data set `MESS-E/V/H-GRNS-2-GRS-RAWDATA-V1.0`). One sample = one 3600 s
accumulated spectrum (one `GRS_RAW` table row), counts emitted unchanged as
little-endian uint16.

## Scope

- Product: `GRS_RAW2011DDDZZZ.DAT` daily tables, fixed 32792-byte rows
  (`label/grs_hpge_raw.fmt`): 24-byte big-endian header (MET, ACCUM_TIME,
  MIDPOINT_MET, ORBIT_NUMBER, START_BIN, NUMBER_OF_BINS, GRS_PRIORITY_LEVEL,
  MISSING_DATA_PACKETS, BAD_DATA_FLAG) + `HPGE_RAW`, 16384 x MSB uint16.
- Days: the "Mercury Orbit ... Ge" operational periods listed in the data set
  catalog `document/mess_grsedr_ds.txt` (2011 DOY 082-154, 162-165, 167-186,
  201-206, 209-249, 251-260). The catalog says periods with high voltage down
  or broad energy resolution are already removed. From these, the non-safing
  SPE days the catalog says to eliminate are removed (DOY 214, 216, 217, 221,
  251, 252). That leaves 148 days; the 45 whose files contain no 3600 s row
  (long accumulations there are 1200 s) are not downloaded, so **103 products**.
- Rows: `ACCUM_TIME == 3600`, `START_BIN == 0`, `NUMBER_OF_BINS == 1024`,
  `MISSING_DATA_PACKETS == 0`, `BAD_DATA_FLAG == 0`. That is 1,829 rows,
  pinned per day in `sources.tsv`.
- Count gate: drop a spectrum that is constant, has a channel at 65535, or
  totals outside [300,000, 1,000,000] counts (listed in
  `filtered/<id>/build_summary.json`). Probe evidence: 206 spectra sampled two
  per day from these days hold 445k-714k counts, while 3600 s spectra on
  catalog-excluded neighbouring days hold 2.5M-13.5M (SPE) or 0 (HV off).
  Realized build: 0 drops; all 1,829 spectra hold 439,891-714,395 counts,
  channel maxima 2,345-4,740, zero fraction 0.017-0.034.
- Realized output: 1,829 samples x 16384 values = 59,932,672 bytes
  (103 products); verify.sh and gate.py pass, and zlsim gives verdict OK
  (nearest family distance 0.096, threshold 0.05).

### Excluded on purpose (homogeneity)

- 60 s (periapsis, ~8.9k counts, 84% zeros), 157 s, 300 s, 1200 s and
  transition-length rows (e.g. 3065-3270 s, 576-593 s): different count
  regimes.
- 2011-09-18..10-10: not covered by the catalog's table, and the probed
  3600 s spectra there include undocumented SPE-like enhancements (DOY 265,
  266, 278: 0.6M-3.7M counts).
- From 2011-10-11 onward: the catalog documents "anomalous counts in the
  low-energy (< 300 keV) portion" for the rest of the detector's life, high
  voltage changes (3200 -> 2700 -> 3200 -> 2400 V), anneals in December 2011
  and in 2012, and cryocooler failure on 2012-06-15.
- Days 162-165 follow the June 2011 SPE downtime and run somewhat hotter
  (550k-714k counts, decaying activation) but are inside a documented Ge
  period and the same detector state, so they are kept.

## NUMBER_OF_BINS = 1024

The FMT and SIS describe NUMBER_OF_BINS only as "Number of bins in the raw
spectra". It reads 1024 in every row of the 2011 files probed (37,437 rows),
while the SIS section 2 says the HPGe raw EDR "is the counts in each of the
16384 bins". Decoded 3600 s rows are populated across all 16384 channels
(zero fraction ~0.02-0.04, structure up to channel ~15,000). The full
16384-value `HPGE_RAW` array is therefore emitted.

## Scripts

- `discover.sh` (metadata only, already run; not needed for a rebuild): fetches
  `index/index.tab`, the volume MD5 manifest `messgrs_1001_200430.md5`, the
  month listings and the 24-byte row headers (HTTP multi-range, <= 250 ranges
  per request), then writes `sources.tsv`.
- `download.sh`: fetches the 103 .dat/.lbl pairs and the FMT, 742,814,806 bytes
  in total, resumable. Checks each file's pinned size and volume-manifest MD5,
  the label (fixed 32792-byte records, row count, `GRS_HPGE_RAW.FMT`, MERCURY
  ORBIT), the FMT column layout and the pinned qualifying-row count per day.
- `build.sh` -> `scripts/grs.py build`: local files only; writes
  `samples/<id>/grs_hpge_raw_3600s_spectrum_u16/grs_raw2011DDDzzz/rowNNNNN_orbitNNNN.bin`
  and `index/<id>/samples.jsonl`. The index carries MET, midpoint MET, orbit,
  priority level, total counts, min, max and zero fraction as metadata.
- `verify.sh` -> `scripts/verify_grs.py`: independent decoder (int.from_bytes,
  array byteswap). It re-checks MD5s, label and FMT, re-applies the filters and
  gate, byte-compares every sample, and checks the index, the sample listing,
  the dropped set and the manifest totals. It rejects degenerate spectra
  (< 100 distinct values, zero fraction > 0.5, max <= 255) and duplicates.

## License

NASA PDS public archive under the NASA SMD scientific information policy
(<https://science.nasa.gov/researchers/science-data/science-information-policy/>):
"It is Science Mission Directorate (SMD) policy, consistent with NASA and
Federal policies, that information produced from SMD-funded scientific research
activities be made publicly available." This is the same basis as the accepted
`nasa_pds_m2020_pixl_xrf_histograms_u16` and other `nasa_pds_*` recipes. There
is no explicit CC/PD text on the volume and no stated restriction.

## Caveats

- Download efficiency: whole daily files are fetched, so each one can be
  verified against the official MD5. The kept 3600 s rows are ~8% of the
  742.8 MB (59.9 MB primary). A byte-range fetch of only the kept rows would be
  ~60 MB, but nothing official would check those bytes.
- Nearest families by modality: `nasa_pds_m2020_pixl_xrf_histograms_u16`
  (4096-channel SDD X-ray histograms, ~50% zeros) and the downstream BATSE
  16-channel i16 counts. The staged `nasa_pds_odyssey_grs_cgs_gamma_spectra_f32`
  is another mission's calibrated float32 product at a different width.
