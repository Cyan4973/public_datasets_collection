# MESSENGER GRS HPGe raw gamma-ray spectra uint16 development

## Outcome

Accepted `nasa_pds_messenger_grs_hpge_gamma_spectra_u16` from the NASA PDS
Geosciences Node volume `MESSGRS_1001` (data set
`MESS-E/V/H-GRNS-2-GRS-RAWDATA-V1.0`).

Each sample is one raw 16384-channel pulse-height spectrum from the
cryocooled high-purity germanium (HPGe) detector of the MESSENGER Gamma-Ray
Spectrometer, accumulated over 3600 s in Mercury orbit (2011). This is the
corpus's first planetary gamma-ray spectrometer family. Its modality
(photon-count energy histograms) is shared with the accepted
`nasa_pds_m2020_pixl_xrf_histograms_u16`, so novelty is recorded as new
content in a known modality. zlsim rates it OK: the nearest family is
`openalex_source_h_index_u16` at distance 0.0961 (loss 0.0813), and PIXL XRF is at 0.118.

## Source and rights

- Source: `https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-grns-2-grs-rawdata-v1/messgrs_1001/`
- Products: 103 `GRS_RAW2011DDDZZZ.DAT` daily tables with their PDS3 labels,
  plus `label/grs_hpge_raw.fmt` (MD5 `d15cb29d912133051e30fc343f26f344`)
- Downloaded bytes: 742,810,336 (tables + labels) + 4,470 (FMT)
- Pinning: `sources.tsv` (SHA-256
  `92e728813c2f2072709779b83d698b35b8e22d84aae28a9817db5b54f4637645`) lists
  URL, byte size and volume-manifest (`messgrs_1001_200430.md5`) MD5 of every
  file, plus the row count and qualifying-row count per day
- License basis: NASA SMD scientific information policy ("information
  produced from SMD-funded scientific research activities be made publicly
  available"). MESSENGER is a NASA Discovery mission, and its EDRs are archived
  anonymously in NASA PDS. This is the same basis as the accepted PIXL, Diviner,
  CRaTER and ChemCam NASA PDS recipes. The volume carries no explicit CC/PD
  text and no restriction.

## Shape and conversion

Each `GRS_RAW` row (32,792 bytes, fixed length) holds a 24-byte big-endian
header (MET, ACCUM_TIME, MIDPOINT_MET, ORBIT_NUMBER, START_BIN, NUMBER_OF_BINS,
GRS_PRIORITY_LEVEL, MISSING_DATA_PACKETS, BAD_DATA_FLAG) followed by
`HPGE_RAW`, 16384 x 2-byte MSB unsigned integers (START_BYTE 25). One row is
one accumulated spectrum. The SIS defines the raw product as "the counts in
each of the 16384 bins after this accumulation period". The only conversion
is the big-to-little-endian byte swap; header fields go to the index as
metadata.

Selection for homogeneity:

- Days: the six "Mercury Orbit ... Ge" operational periods of the data set
  catalog (2011 DOY 082-154, 162-165, 167-186, 201-206, 209-249, 251-260;
  high-voltage-down and broad-resolution periods already removed by the
  catalog), minus the catalog's non-safing SPE days 214, 216, 217, 221, 251
  and 252. Of the remaining 148 days, the 45 with no 3600 s row are not
  downloaded (their long accumulations are 1200 s).
- Rows: `ACCUM_TIME == 3600`, `START_BIN == 0`, `NUMBER_OF_BINS == 1024`,
  `MISSING_DATA_PACKETS == 0`, `BAD_DATA_FLAG == 0`. The 60 s, 157 s, 300 s,
  1200 s and transition-length rows (20,817) are different count regimes and
  are excluded.
- Excluded periods: 2011-09-18..10-10 (SPE-elevated, outside the catalog
  table) and everything from the 11 Oct 2011 anomalous-count onset onward
  (HV changes, anneals, 2012 cryocooler failure).
- Count gate: drop a spectrum that is constant, has a channel at 65535, or
  totals outside [300k, 1M]. No spectrum was dropped.

## Accepted output

- Products: 103
- Primary samples: 1,829 (one 3600 s spectrum each)
- Values per sample: 16,384
- Primary values: 29,966,336
- Primary bytes: 59,932,672
- Total counts per spectrum: 439,891-714,395 (median ~476k)
- Channel maxima: 2,345-4,740
- Zero fraction: 0.017-0.034
- Dropped by the count gate: 0

## Judge checks

- `gate.py`: PASS, no warnings (values 29,966,336; median 16,384).
- `verify.sh` run by the judge: `verify ok: 103 products, 1829 spectra,
  59932672 bytes, dropped 0` (independent decoder, MD5 re-hash, per-sample
  byte compare, index and manifest totals).
- `build.sh` / `verify_grs.py` contain no network calls. No credential
  patterns appear in any script.
- Bytes: decoded 7 samples with `struct` and spot-checked 2 samples
  byte-exact against their source rows. The structure is physical: zero
  threshold below channel ~25, the Ge activation line at channel ~113
  (~68 keV), a falling continuum, and a ~29k-count pulser peak near channel
  15,000 drifting with gain. The spectra are independent: midpoint = MET+1800
  everywhere, the minimum MET gap between kept rows is exactly 3,600 s, and
  neighbours differ by ~12.7% L1.
- Documents: I fetched `document/mess_grsedr_ds.txt` and `document/grsedrsis.txt`.
  The Ge period table, the SPE days, the 11 Oct 2011 anomaly onset and the
  16384-bin definition all match the recipe. The catalog's second SPE list
  (3-4 Jun, 1/3-4/8 Aug, 7-8 Sep) is covered: DOY 213/215/220/250 have no
  3600 s rows, and the DOY 154 spectra (477-500k) match DOY 153. DOY 162-168
  run hotter (510k-714k, decaying activation after the June SPE safing) inside
  the same documented state.
- Rights: opened the NASA SMD policy page; the quote is verbatim.
- Novelty: `novelty.py --url/--terms/--type/--instrument/--archive`. There
  are no MESSENGER GRS recipes. Odyssey GRS f32 was rejected (breadth), and
  downstream has no gamma or MCA spectra. Labelled new_content_same_modality
  because PIXL XRF u16 shares the histogram modality.
- Cosmetic note: the manifest `description` says "five" SPE days. Six are
  excluded, and `deterministic_notes` and the README list all six correctly.
