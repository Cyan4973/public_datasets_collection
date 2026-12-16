# HST COS FUV raw time-tag photon event TIME (float32): development

## Outcome

Accepted `mast_hst_cos_fuv_rawtag_photon_time_f32`. This is the first 32-bit photon event-time family. The only other family with this quantity is `fermi_gbm_tte_nai_photon_arrival_times_f64`, which is 64-bit, uses trigger-relative MET and has no tick lattice.

- `mast_fuse_fuv_ttag_raw_pha_u8` keeps only the 8-bit pulse heights of a different mission.
- `fermi_lat_weekly_photon_events_f32` carries energy and direction, not time.
- Novelty kind: new content in a known modality (photon_event_times), from a new instrument and source.

## Source and rights

- Source: MAST HST product download endpoint, `https://mast.stsci.edu/api/v0.1/Download/file?uri=mast:HST/product/<rootname>_rawtag_a.fits`.
- Selection: done by `discover.py` with the CAOM API (`Mast.Caom.Filtered`, then `Mast.Caom.Products`), restricted to `dataRights=PUBLIC`.
- Files: 144 rawtag_a files, 661,063,680 bytes.
- Per-file pins in `sources.tsv`: size, NAXIS2, EVENTS data offset, first and last TIME float32 bit patterns, ETag and Last-Modified.
- SHA-256: COS raw files carry no CHECKSUM and MAST regenerated them in 2026-07, so the hash is recorded at download time and enforced by build.sh and verify.sh.
- License: the MAST Data Use Policy (`https://archive.stsci.edu/publishing/data-use`) says "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0". Its not-public-domain list names only DSS and GSC (plus CC BY community HLSPs), and HST mission data are none of these. `download.sh` re-fetches the page and checks these sentences. This is the same basis as the accepted `mast_fuse_fuv_ttag_raw_pha_u8` and `mast_jwst_*` recipes.

## Shape and conversion

- Natural record: one COS FUV segment-A TIME-TAG exposure, i.e. one rawtag_a file. Its sample is the full EVENTS.TIME column in stored, time-sorted order.
- Decoding: pure-stdlib FITS. TIME is located by TTYPE and must be TFORM `1E` in seconds with no TSCAL/TZERO. The row offset is computed from the TFORMs (NAXIS1=9).
- Values are bit-exact from the source: only the byte order changes from big- to little-endian, and nothing is recomputed as k×0.032.
- Every event is kept, including stim pulses, lamp flashes and dark counts, which the raw file does not flag.
- Not emitted: RAWX, RAWY, PHA and the GTI table. Segment B, NUV and corrtag products are excluded.
- Selection rules: EXPFLAG=NORMAL and NAXIS2 ≥ 100,000.
- End bound: EXPTIME + 1 s. 2009 exposures overshoot EXPTIME by up to 0.224 s, and some exposures stop up to 726 s early; the README documents both.

## Accepted output

- Primary series: `cos_fuva_rawtag_event_time_f32` (float32, IEEE-754, little-endian)
- Samples: 144 (144 proposals, 8 per year 2009–2026, 133 target names)
- Gratings: G130M 70, G140L 47, G160M 27
- Primary values: 72,644,946
- Primary bytes: 290,579,784
- Values per sample: min 107,944, median 277,234, max 2,139,323
- Distinct ticks per sample: min 3,127, median 43,560.5, max 151,873
- EXPTIME: 100–5,235 s; largest TIME 5,235.2 s
- Count rate: 1.1–589 events per tick (median 6.0)
- Aggregate decoded SHA-256 (samples concatenated in index order): `35ece971665a10c60f8063707bcc19b025926ee78931fc4d1bef752c0c9c9261`
- Strict v2: STRONG
  - best_bf 69.89, top operation `zl.tokenize_numeric`, gap_pct 5.3
  - nearest family `local:nvd_cves_recent:nvd_published_at`: fdist 0.6189, d_bf 1.74, c_top3 1.89
  - no redundant, sibling, fill or interleave flags

## Judge checks

- **Gate:** `gate.py staging/mast_hst_cos_fuv_rawtag_photon_time_f32` passed with no warnings.
- **Verify:** I ran `bash verify.sh`: exit 0 in 63 s, 144/144 samples ok, and every line reports `lattice_dev_ulp=0.00`.
- **Independent decode:** my own stdlib FITS parser decoded laaf03i8q, ldf451mcq and lfrg03rkq.
  - Headers are TIME 1E seconds, RAWX 1I, RAWY 1I, PHA 1B, with NAXIS1=9.
  - Sample bytes match my decode exactly.
  - 100% of values equal f32(round(t/0.032)×0.032).
- **Distributions:** I looked at 7 samples spanning dark-like to bright targets.
  - Steps are 0 or a whole number of ticks.
  - The mode share is at most 0.0009, so there is no fill.
  - zlib-6 ratios range from 2.4× for faint targets to about 377× for the brightest. These are different count rates from one process, not a mix of regimes.
- **Build path:** `build.sh` and `build.py` read only local `.data/downloads` and the recipe's `sources.tsv`. There are no credentials in any script, and PI names are absent from the index and `sources.tsv`.
- **Rights:** I read the downloaded policy page myself and confirmed the CC0 sentence, the end-of-exclusive-access sentence and the DSS/GSC-only restricted list.
- **Novelty:** I ran `novelty.py` with the URL, the terms rawtag, COS, time-tag, photon event, event list and corrtag, and with `--type photon_event_times`. The only same-type family is Fermi GBM f64. There is no COS family in local recipes, the registry, the ledger or downstream.
- **Minor discrepancy:** the builder summary says the smallest sample has 5,814 distinct ticks. The actual minimum is 3,127 (ldf451mcq), still far above verify's 500 threshold. This does not affect acceptance.
