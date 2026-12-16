# lambda_wmap_uncal_tod_radiometer_counts_f32

- Date: 2026-12-15
- Status: rejected
- Candidate dataset: WMAP DR5 uncalibrated time-ordered data, raw differential-radiometer detector counts, as float32. One representative detector per band (K113, KA113, Q113, V113, W113), one UTC day per sample, 16 days spread over 2001–2010.
- Source: NASA LAMBDA, https://lambda.gsfc.nasa.gov/product/wmap/dr5/tod_uncal_get.html. There are 164 tar.gz files of about 1.21 GB. The first member of each tar is a daily FITS file of 204,272,640 bytes, whose "Science Data Table" has 56,250 rows × 3500 B with 40 detector columns of TFORM nE.
- Why it looked promising:
  - NASA public data under the same rights basis as the accepted `nasa_wmap_healpix_sky_maps_f32`.
  - A raw time-domain radiometer regime, unlike the sky maps.
  - float32 is the archive's native storage type (big-endian IEEE-754).
  - A bounded gzip prefix made it possible to fetch only one day per tar.
- Failure class: hollow width (widened 16-bit integer codes stored as float32)
- What happened:
  - The full recipe was built and worked. `download.sh` fetched 16 bounded gzip prefixes totalling 974,159,872 bytes. Each 8 MiB range request was checked for 206 and an exact Content-Range, the ustar header and FITS schema were validated, and the prefix and member SHA-256 were pinned.
  - `build.sh` emitted 80 samples, 320,400,000 bytes in total. `verify.sh` independently re-derived them with byte identity. `gate.py` passed.
  - The gate warned on all 5 series that every float value is integral.
  - A full measurement confirmed that the 32-bit container holds 16-bit integer information, so the candidate was rejected under the width-honesty criterion.
- Evidence:
  - All 80,100,000 values are finite whole numbers in 12,348..32,381, which fits u16 and even i16.
  - Range per band:

    | band | range |
    |---|---|
    | K113 | 31,987–32,381 |
    | KA113 | 31,300–31,584 |
    | Q113 | 25,499–25,767 |
    | V113 | 18,961–19,107 |
    | W113 | 12,348–12,522 |

  - The lowest 9 mantissa bits are always zero (10 for W), so the least-significant byte is always 0x00.
  - Order-0 entropy is 3.8–4.9 bits per 32-bit value, with 37–357 distinct values per day-column.
  - The FITS headers' `TUNIT='mK'` and "calibrated" comment are boilerplate; the values are raw counts.
  - `criteria.md` says: "Widening (u16 codes stored as f32 ...) is a gratuitous mirror. A '32-bit' family of small counts that never leave the u16 range is hollow".
  - Precedent: `openipf_powerlifting_attempt_kg_f32` was rejected as a widened half-precision code even though the archive stored it natively as float32.
- Logs:
  - `.data/pipeline/logs/lambda_wmap_uncal_tod_radiometer_counts_f32/download.20261215_225823.log`
  - `.data/logs/lambda_wmap_uncal_tod_radiometer_counts_f32/build.latest.log`
  - `.data/logs/lambda_wmap_uncal_tod_radiometer_counts_f32/verify.latest.log`
- Decision:
  - Rejected for the 32-bit target.
  - Re-typing the counts to u16 is not native-width either and would be a different candidate, so it was not done.
- Retry conditions:
  - Author a separate candidate on the WMAP DR5 *calibrated* TOD archives (`tod_cal2ch_get.html` or `tod_cal4ch_get.html`), but only after a probe shows the calibrated detector columns are non-integral float32 with many distinct values per day. The bounded-gzip-prefix and FITS parser from this staging recipe can be reused.
  - Alternatively, retry the uncalibrated archive only if the corpus policy changes to admit archive-native integral float32 regimes.
