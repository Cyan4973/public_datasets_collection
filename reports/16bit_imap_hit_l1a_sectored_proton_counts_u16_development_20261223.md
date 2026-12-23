# IMAP HIT L1A sectored energetic-proton counts uint16 development

## Outcome

Accepted `imap_hit_l1a_sectored_proton_counts_u16`: native little-endian uint16 per-minute energetic-proton (H) counts in the 15 azimuth x 8 zenith angular sectors of the High-energy Ion Telescope (HIT) on NASA's IMAP spacecraft at Sun-Earth L1. Each sample is one released UTC day.

This recipe retries `imap_hit_l1a_sectored_proton_counts_u8`, rejected on 2026-12-23 because SEP-day counts overflow uint8. It meets that record's retry condition:
- native 16-bit telemetry word;
- every released day kept unchanged;
- an explicit dynamic-threshold policy: state-1 minutes are kept and flagged in an auxiliary uint8 series.

It is the first HIT family in the corpus. The other IMAP families cover CoDICE-Hi/Lo direct events, IDEX TOF waveforms, GLOWS DE/histograms and SWE CEM codes, which are different instruments and quantities.

## Source and rights

- Source: IMAP Science Data Center query/download API, `https://api.imap-mission.com/query?instrument=hit&data_level=l1a&descriptor=counts-sectored`. It lists 240 released rows over 166 days, 2026-05-19..2026-10-31, and a re-query on 2026-12-23 gave the same listing.
- Files: 166 highest-version daily CDFs (v001.0002..v001.0008), 63,760,481 bytes in total.
  - Path, size, S3 ETag (MD5) and Last-Modified are pinned in `sources.tsv`, whose SHA-256 is `639e87151627ac5d2e2df6ca89bdde90cf8f3ebcc4dd3fab464139658824c8af`.
  - Files are fetched anonymously through a fresh 302 to a presigned S3 URL. No URL or credential is stored.
- License: CC0-1.0. The NASA Science Data license (https://science.data.nasa.gov/about/license) says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - The in-file Project is `STP>Solar Terrestrial Probes`.
  - The in-file `Rules_of_use` ("publicly released and citable") and `Acknowledgement` (attribution courtesy) are not restrictive notices.
  - A SPASE record for IMAP MAG L2 lists CC0-1.0.
  - This is the same basis as the accepted IMAP recipes.

## Shape and conversion

- Decode: a pure-stdlib CDF v3 reader (`cdf3.py`, the repository reader copied from the CoDICE recipe) walks the zVDR chain, then the VXR tree, then the GZIP CVVRs.
- Selection: for each minute record r in epoch order with s = `hdr_minute_cnt[r] % 10`, if s < 3 the recipe keeps `h_sectored_counts[r, s, 0:15, 0:8]` (stored as a CDF_INT8 container, UNITS=counts).
  - The two other H slots must be entirely FILLVAL (-2**63), and so must all three slots on minutes where s is 3..9.
  - The kept block must equal `sectorates[r]`.
  - Values must lie in 0..8191, the range where `decompress_rates_16_to_32` is the identity. Anything outside fails the build; nothing is clipped.
- Telemetry gaps stay gaps: epoch step and minute counter must agree. 2026-06-06 keeps its real 20-minute gap and holds 426 blocks.
- Output: one sample per day, LE uint16, in stored minute x azimuth x zenith order (51,840 values on a gap-free day).
  - The three H energy ranges (2.5, 4.9 and 7.7 MeV/n) follow the instrument's own minute rotation 0,1,2, in blocks of 120 values.
  - Auxiliary: `hdr_dynamic_threshold_state`, one byte per block.
- Independent verify: `verify_samples.py` has its own CDF walker and shares no code with the build. It re-derives every sample byte for byte.

## Accepted output

- Samples: 166 primary and 166 auxiliary.
- Primary values: 8,604,720.
- Primary bytes: 17,209,440. Auxiliary bytes: 71,706.
- H blocks: 71,706 (165 gap-free days x 432, plus 426 on 2026-06-06).
- Sample size: minimum 51,120 values, median 51,840, maximum 51,840.
- Value range: 0..7,841, with 4,540 distinct values family-wide and 61.5% zeros.
- Per-day maximum deciles: 2, 2, 3, 4, 7, 11, 17, 38, 269. 17 days have a maximum of 256 or more.
- Dynamic-threshold state 1: 3 days (2026-07-31: 177 blocks, 2026-08-01: 381, 2026-09-15: 8), kept unchanged.
- Aggregate SHA-256 of the primary samples concatenated in day order: `3ce7d9a62b1a6392d1db83ed0de68a8e36acc948fbf1d648b878268001aaf83d`.
- Strict v2: OK.
  - Nearest family: `gleif_other_validation_authority_count_u16` at fdist 0.203, d_bf 0.10, c_top3 0.35.
  - best_bf 27.2 (top op `zl.range_pack`), production gap -0.09%.
  - No redundant series and no sibling clones.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `bash verify.sh` myself. The selftest passed, and all 166 primary and auxiliary samples were re-derived byte-equal; the index fields and manifest totals match.
- **Local-only build:** `build.sh` and `verify.sh` read only local files. A grep found no network use outside the authoring-time `discover.py`.
- **Pins:** the `sources.tsv` SHA-256 matches the pin in `download.sh`, and its sizes sum to the manifest's 63,760,481 bytes.
- **Bytes:** I decoded all samples with `struct`.
  - The value histogram falls smoothly from 0 (5.29M) through 1 (908k), 2 (429k) and 3 (260k), as Poisson counts should.
  - Above 4096 there are 675 distinct values, 347 of them odd, with no exponent lattice. The decompression was the identity, so these are the raw 16-bit words and the width is honest. The high byte is nonzero in 1.9% of values.
  - Physics: mean counts per energy range fall 0>1>2 (07-31: 1021/806/450); SEP days show zenith anisotropy (sectors 0-2 at about 0.2 share each); azimuth is flat, as expected for a spinner.
- **Structure:** in my own cdf3 parse of the 2026-08-01 file there are 1,440 records. Slot occupancy is exactly `{minute%10 = k -> slot k}` for k = 0..2 (144 each), with no slot filled on minutes 3..9. The global attributes carry no restrictive notice.
- **Rights:** I opened the downloaded NASA license page and the SPASE record myself; both carry the quoted CC0 text.
- **Novelty:** `novelty.py --url` crashes on malformed regex and shell-variable URLs in three unrelated recipes (`exomol_trans_einstein_a_f32/discover.sh`, `nist_linear_axis_testbed_rail_degradation_imu_rate_gyro_f64/download.sh`, `staging/modis_active_fire_mask_u8`). This is a tool robustness bug to fix separately, so I ran the tool through a tolerant wrapper.
  - Matches are only the same-host IMAP recipes for other instruments and the rejected u8 attempt.
  - `--type` and `--instrument` return 0 matches, and downstream has none.
  - Comparable energetic-particle telescope counts exist only at 8 bits (POES MEPED, THEMIS SST), so this is new content in a known modality.
- **Fill warning (mode_share 0.9966):** justified by the source. Quiet-time MeV proton rates per sector-minute are about 0.003-0.2 counts. 81 of 166 days have one value at 80% or more, and the prior retry condition required keeping all days unchanged. The family also carries 17 high-intensity SEP days with hundreds to thousands of distinct values.
- **Energy-range interleave:** the three ranges share one unit and interleave in 120-value blocks in the instrument's native time rotation. This is accepted as natural sweep order, consistent with the accepted SWE, CoDICE, CAPS ELS and GBM precedents. No interleave lag warning was raised.
- **Volume:** the whole released population (166/166 days). It is modest at 17.2 MB, but it is the whole source, and the source grows with SDC releases.
