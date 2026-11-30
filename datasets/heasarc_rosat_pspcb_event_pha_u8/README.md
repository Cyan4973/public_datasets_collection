# ROSAT PSPC-B pointed observations: per-photon PHA channels (uint8)

Raw pulse-height-analyser (PHA) channel of every accepted soft X-ray event
(0.1-2.4 keV) from the ROSAT Position Sensitive Proportional Counter B, one
sample per pointed observation, in stored (arrival-time) order. Values are the
FITS `PHA` (1..256) minus one, so each byte is the hardware 256-channel ADC
code 0..255.

- Source: NASA HEASARC, `https://heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data/`
- Records: 393 observations (`<group>/<seq>/<seq>_bas.fits.Z`, RDF "BASIC"
  product, STDEVT table), 1991-10-29 to 1994-09-07, 343 target names across all
  eight science target classes (stars, CVs, X-ray binaries, SNR, galaxies, AGN,
  clusters, miscellaneous).
- Size: 531,239,778 bytes downloaded (.Z), 27,206,613 uint8 values emitted
  (median 41,986 events per observation, range 1,063-623,449).
- Rights: HEASARC "HEASARC materials are all available freely for your use"
  (data_policy.html, only XMM-Newton has agency-specific terms) and the NASA
  SMD Scientific Information Policy. Same basis as the accepted NICER recipes.
  Acknowledge HEASARC (citation in `manifest.toml`).

## Homogeneity rules

One compression regime: one detector, one gain epoch, one product type.

- `INSTRUME='PSPCB'` only. PSPC-C (used until early 1991) has its own gain.
- Only observations whose `DATE-OBS` falls after **1991-10-14**. HEASARC's
  PSPC response matrix page puts the PSPC-B gain change there:
  `pspcb_gain1` is "valid for PSPCB data taken BEFORE 1991 Oct 14", and
  `pspcb_gain2` is valid "AFTER 1991 Oct 14". The earliest selected
  observation is 1991-10-29. Discovery skipped 230 probed pre-cutover RORs.
- Pointed science observations only: `OBS_MODE='POINTING'`, groups
  200000-900000. The excluded groups are `000000` (mispoints and dummy
  pointings), `100000` (calibration), `rass/` (survey) and `tmp/`.
- `FILTER='NONE'` (the boron filter is excluded) and `SETUPID='NOMINAL'`.
- One sequence directory per ROR number: `n00`, else the lowest `aNN`. Merged
  `mNN` and pre-RDF suffix-less directories are never used. An `aNN` can be a
  reprocessing of the same pointing, so taking one sequence per ROR rules out
  duplicated photons. verify.py also rejects identical streams.
- Raw `PHA` only, never `PI`. PI is gain- and position-corrected, spans
  1..500, and is a derived product.
- Every observation must have at least 1,000 events.

## Selection (discover.py)

The 3,554 RORs are sorted and cut into 400 equal strata. In each stratum,
discover.py walks forward to the first ROR whose bas file passes a 64 KiB
header probe, decoded with `scripts/unlzw.py`. Seven strata yielded nothing.
The result is pinned in `sources.tsv`: URL, .Z size, STDEVT NAXIS2,
CHECKSUM/DATASUM strings, DATE-OBS, and metadata. The PI name is never
recorded. Re-run with `python3 discover.py --strata 400` (network: curl).

## Pipeline

- `download.sh`: curl (`-C -`, speed-limit/speed-time, retries) into
  `downloads/<id>/bas/`. Each file must pass all of these checks:
  - 1f9d magic and the pinned size;
  - `gzip -dc` decompression;
  - the HDU chain ends exactly at EOF;
  - the FITS ones-complement CHECKSUM of every HDU;
  - the selection and schema rules;
  - the pinned NAXIS2, CHECKSUM, DATASUM and DATE-OBS;
  - PHA within 1..256.

  The SHA-256 of each .Z goes into `download_plan.tsv`. The HEASARC data
  policy page is fetched and checked as rights evidence.
- `build.sh`: works from local files only. It checks each SHA-256, runs
  `gzip -dc` to memory, repeats the full validation and writes
  `samples/<id>/rosat_pspcb_stdevt_pha_u8/<seq>.bin` (PHA-1 as uint8). It
  also writes `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`
  (with the aggregate histogram).
- `verify.sh`: self-tests the LZW decoder first. It runs on synthetic .Z
  streams at maxbits 10/12/16, with and without CLEAR, and each stream is
  cross-checked against gzip. verify.sh then re-derives every sample without
  gzip and without `rosat_fits.py`:
  - pure-Python LZW decompression;
  - an independent FITS card reader;
  - word-by-word checksum sums;
  - struct row unpacking from TFORMn.

  It byte-compares every sample and checks the index, the manifest totals,
  degeneracy (at least 20 distinct values, mode share at most 0.5), duplicate
  streams, year coverage and the aggregate alphabet.

## Notes and caveats

- The STDEVT table holds events accepted by SASS screening, so the residual
  particle background is included. The REJEVT table is not used. In the
  realized output PHA-1 spans 6..234 except three singleton events (5, 235,
  248); 232 distinct values, about 65% of events at 6..30.
- Rows are kept in stored order. 12 of 393 files have 1-8 TIME decreases
  at row boundaries (counted in the index as `time_decreases`); they are not
  re-sorted.
- The PHA gain still drifts slowly with time and detector position inside the
  post-1991-10-14 epoch; SASS corrects for this only in PI. The material is
  the raw ADC code, so this drift is part of the signal.
- Extraction ratio: about 22 bytes of FITS row and about 19.5 bytes of .Z per
  emitted byte. This is tolerable because no leaner per-event PHA product
  exists, and the kept signal is 27 MB of genuine 8-bit spectral codes.
