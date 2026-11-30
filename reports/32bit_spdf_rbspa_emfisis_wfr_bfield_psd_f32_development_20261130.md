# RBSP-A EMFISIS WFR search-coil magnetic wave PSD float32 development

## Outcome

Accepted `spdf_rbspa_emfisis_wfr_bfield_psd_f32`. It holds the native float32 magnetic-field wave power spectral density (nT^2/Hz) measured by the EMFISIS search-coil magnetometer on Van Allen Probe A. The data are the three diagonal auto-spectra `BuBu`, `BvBv` and `BwBw` of the Waveform Receiver (WFR) Level-2 spectral matrix: one 65-channel quasi-logarithmic spectrum, 2.14 Hz to 11.24 kHz, every 6 s.

This is the corpus's first space-plasma wave spectral-density family. Plasma-wave material otherwise exists only as raw u8 waveforms (Cassini RPWS, Voyager PWS). RBSP is otherwise present only through `rbsp_ect_rept_l3_pitch_angle_electron_flux_f64`, a different instrument, quantity and width. Time-frequency power spectra already exist in the corpus (radio dynamic spectra at u8, an f32 hydrophone PSD in dB), so this is a new quantity rather than a new modality.

## Source and rights

- Source: NASA GSFC HelioCloud public bucket `gov-nasa-hdrl-data1`, the SPDF CDAWeb mirror at `spdf/cdaweb/data/rbsp/rbspa/l2/emfisis/wfr/spectral-matrix-diagonal/YYYY/`. Access is anonymous HTTPS and the bucket is not requester-pays.
- Population: 2,599 daily files (2012-08-30..2019-10-14). 429 file names are exactly v1.6.4. Of those, 350 complete-size days also carry in-file `Data_version` 1.6.4 and `Software_used` wfr_spectra_calibrator.pro version1.2.1.
- Pinned: 40 keys in `sources.tsv` (SHA-256 `dd9b05fdde50d9730163e6c0ba5752e7724b195e4b2bb9f56baf54e09c941a01`). Each pins size, S3 ETag (single MD5 or 8 MiB multipart) and LastModified. Download: 692,428,979 bytes.
- License: CC0-1.0. The NASA Science Data license page states that data from NASA-led missions "are licensed as Creative Commons Zero. There are no restrictions on the usage of these data" unless a file carries a restrictive notice. The DataCite record of the parent product DOI 10.48322/be1v-n754 (WFR Cross Spectral Matrix L2 6 s, publisher NASA SPDF) carries rightsIdentifier `cc0-1.0`. `download.sh` re-fetches and checks both.
- The in-file `Rules_of_use` points to the EMFISIS use policy. That page is a publication-courtesy guideline (notify the PI, offer co-authorship, circulate drafts). It names no license and imposes no use or redistribution restriction, so it is treated as an attribution request, as the accepted REPT recipe treats its own pointer.

## Shape and conversion

- Each natural record is one zVariable of one daily L2 CDF. A sample is the day's 6 s records x 65 bins, row-major with frequency fastest, written as raw little-endian float32 to `samples/<id>/<series>/<YYYYMMDD>.f32`.
- The files are uncompressed CDF v3 with data encoding 1 (NETWORK, big-endian). Each variable is CDF_REAL4 [65] with per-variable GZIP, about 57 CVVRs per variable.
- The recipe inflates each CVVR to exactly its record span, concatenates the records in order and byte-swaps big-endian to little-endian. No arithmetic is applied.
- Missing values: a record is kept only if all 65 values on all three axes lie in [VALIDMIN 1e-30, VALIDMAX 1e31]. A day with fewer than 50% valid records would be dropped for all three axes. In practice every record was valid.
- Selection: file name and in-file `Data_version` must both be 1.6.4, and the calibrator must be wfr_spectra_calibrator.pro version1.2.1. Excluded are 71 v1.6.4-named files with in-file version 1.1.3 and 5 with other 1.6.x versions. The recipe takes the nearest eligible day to each of 40 evenly spaced dates over 2016-03-23..2019-10-12.
- Not emitted: the electric auto-spectra EuEu/EvEv/EwEw (different sensor and unit), virtual sums, gains, flags and time tags.
- Deviation from the screener note: v1.4.3 exists for only 26 days, so the single-version rule uses v1.6.4. As a result 2013-2015 are not represented.

## Accepted output

- Days: 40 (2016-04-12..2019-09-25: 9 in 2016, 11 in 2017, 12 in 2018, 8 in 2019); no days dropped
- Source records: 575,981. Kept: 575,981. Fill values: 0
- Series: `bubu_f32`, `bvbv_f32`, `bwbw_f32`, 40 samples each, 149,755,060 bytes each
- Primary samples: 120
- Primary values: 112,316,295
- Primary bytes: 449,265,180
- Sample size: 935,675-936,000 values (14,395-14,400 records x 65). Median 936,000
- Per sample:
  - 35,920-58,439 distinct values
  - top-value fraction at most 0.103%
  - 7.98-12.32 decades of dynamic range
  - no repeated consecutive spectra
- Overall range: 4.8e-14 to 14.1 nT^2/Hz
- zlsim breadth: OK. Nearest family `google_clusterdata2011_task_usage_f32:task_memory_accesses_per_instruction_f32` at distance 0.0945-0.0969

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself (exit 0). The self-test passed, all 120 samples re-derived byte-equal, and the index statistics, manifest totals and the single frequency grid were confirmed.
- I decoded three days myself with a CDF v3 walker that shares no code with the recipe's `cdf3.py` (CDR->GDR->zVDR->VXR->CVVR, gzip, BE->LE). The days were 2016-07-16 (14,397 records), 2018-11-05 and 2019-06-18. All three axes matched the emitted files byte for byte.
- Value inspection:
  - The spectra fall with frequency, from a bin-0 median of about 1e-4 down to a noise floor near 1.3e-10 nT^2/Hz in bin 64.
  - The values use 34-35 float32 exponents, and the low mantissa byte carries 7.88 bits of entropy.
  - Each bin draws on a calibrated-code lattice: about 1,284 distinct values per bin per day and 955-3,260 per bin over 40 days, 78,192 distinct BwBw values overall. This is a source trait of the native L2 float32, which the recipe does not widen.
  - All 120 sha256 values are distinct. The axes are not duplicates: about 0.6% of values are shared, and sd(log10 BuBu/BvBv) is 0.45.
  - The 14.1 nT^2/Hz maximum is 7 values in bins 0-3 over about 2 min on 2018-11-05. It is archived as-is.
- `cdf3.py` differs from the accepted GFZ copy only in its docstring. build.sh and verify.sh use no network. The scripts contain no credentials.
- Rights: I read the stored NASA license page and the DataCite record myself, and fetched the EMFISIS use-policy page. That page sets publication expectations only; it states no license and no restriction.
- Novelty: `novelty.py --url/--terms` found no EMFISIS, WFR or wave-PSD family locally or downstream. `--type/--instrument/--archive` returned 0/0/0.
