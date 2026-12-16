# UCERF3 FM3.1 per-branch rupture-rate float64 development

## Outcome

Accepted `opensha_ucerf3_fm31_branch_rupture_rates_f64`. It holds per-branch annual rupture-rate vectors for Fault Model 3.1 of the UCERF3 grand inversion, taken from the official compound fault-system-solution archive.

This family is new to the corpus. The accepted earthquake recipes hold observed event catalogs (`earthquake_usgs`, `usgs_fdsn_events_large`, `usgs_quakes_month`, `globalcmt_catalog_f64`), ground-motion grids and seismic waveforms. This recipe holds the solved long-term occurrence rate of every possible multi-fault rupture in a hazard model's rupture set. Its native float64 values show:
- exponents spread over up to 25 decades;
- large, branch-specific water-level clusters;
- about 39k distinct values per 253,706-element vector.

## Source and rights

- Source: `full_ucerf3_compound_sol.zip`, the UCERF3 full logic-tree compound solution (2013_05_10 production; each branch is the mean of 10 simulated-annealing runs).
- Download host: `https://data.opensha.org/ftp/ucerf3_erf/` (the OpenSHA project mirror; zenodo.org returns 403 through the proxy).
- Bytes: 849,043,240
- SHA-256: `a4282c6caeebbba0774a4697af65c25b49d3ba04d6dca918bac59649a8833147`
- MD5: `f30e6b6514370760113f332350327d20`. This equals the md5 that the Zenodo record 5519802 lists for `full_ucerf3_compound_sol.zip` (849.0 MB), as shown in the web.archive.org capture of zenodo.org/record/5519802. The mirror is therefore byte-identical to the rights-bearing Zenodo object.
- License: CC BY 4.0. The DataCite rightsList for 10.5281/zenodo.5519802 has rightsIdentifier `cc-by-4.0`, and the record description names this exact file.
- Attribution: Milner (2014), Zenodo 10.5281/zenodo.5519802; Field et al. (2014), BSSA 104(3) 1122–1180; USGS OFR 2013-1165.

## Shape and conversion

- Natural record: one logic-tree branch solution, i.e. one `FM3_1_<branch>_rates.bin` member. Each member is a headerless big-endian IEEE-754 float64 vector written by Java `DataOutputStream`, with 253,706 values, one annual rate per rupture, in the same rupture order for every branch.
- Conversion: `struct.unpack('>253706d')`, then `struct.pack('<253706d')`. Every bit pattern is kept; only the byte order is reversed. Branch labels are stored as index metadata only.
- Excluded:
  - FM3.2 rates, which use a different rupture index space (305,709 ruptures);
  - mags, slips and sect_slips members;
  - info.txt and XML members.
- Subset (72 of 720 FM3.1 branches). The selection is 4 deformation models (ABM, GEOL, NEOK, ZENGBB) × 3 scaling relationships (EllB, HB08, Shaw09Mod) × 3 M≥5 total rates (6.5, 7.9, 9.6) × 2 spatial-seismicity PDFs (U2, U3). Off-fault Mmax is fixed at 7.6 and slip-along-rupture at DsrTap. The dropped axes are bit-level near-clones:
  - DsrUni vs DsrTap: 83.2% of positions bit-identical;
  - EllBsqrtLen vs EllB: 83.4% bit-identical;
  - MMaxOff 7.3 vs 7.6: 58.4% agree within 1e-6.

  All 720 branches would be 1.46 GB, which exceeds the 1 GB cap.
- Known structure among the kept samples: the water level scales linearly with the M5 rate. Between M5-rate siblings, 80–83% of positions are exact (1e-12) scalar multiples equal to the M5 ratio. SpatSeis siblings are scaled piecewise by region, with the largest cluster covering about 50% of positions. Bytes are distinct at every position: single-axis siblings share at most 0.16% bit-identical positions. The inverted, non-water-level rates differ substantially between siblings (median factor about 2.5 for rates above 1e-8). The README's phrase "change the solution broadly" should be read with this in mind.

## Accepted output

- Series: `ucerf3_fm31_branch_rupture_rate_f64` (primary, native_numeric, float64 IEEE-754, little-endian)
- Primary samples: 72
- Values per sample: 253,706 (2,029,648 bytes)
- Primary values: 18,266,832
- Primary bytes: 146,134,656
- Global min: 0.0 (127–480 genuine zeros per sample, 20,995 in total)
- Global max: 0.020865304339844078 (per-sample max ranges from 0.00694 to 0.02087)
- Distinct values per sample: 32,725–43,155
- Largest bit-identical position share between single-axis siblings: 0.0016
- SHA-256 over the concatenated per-sample SHA-256 digests in index order: `59e930a94ab26f367714ff6ad2c9e808ecf57eaaa2c26ee33a588e37a5341daa`
- Strict v2: OK. Nearest family is `tr_train:clickbench_nan_wide` (fdist 0.375, d_bf 0.41, c_top3 0.42). best_bf is 5.76, the top op is `zl.field_lz`, and gap_pct is -2.29.

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings (values 18,266,832, bytes 146,134,656, 72 samples, median 253,706, width 64).
- `verify.sh`, run by the judge: `verify=ok samples=72 bytes=146134656 values=18266832 max_sibling_shared_fraction=0.0016`. Verify raw-inflates each pinned member from its local header, independently of zipfile, and byte-compares it with the byte-swapped source.
- Bytes: decoded samples across all four deformation models with stdlib `struct`. Values are finite and non-negative. Decade histograms peak at 1e-11 to 1e-9; ABM has a stable 25.4k-value tail below 1e-14. Only zeros round-trip through float32, so the width is honest. The mode share is at most 3.1%.
- Siblings: measured bit-identity, within-1% agreement, within-1e-6 agreement and constant-ratio share for kept and dropped axes. This confirmed the builder's near-clone figures and surfaced the M5 and SpatSeis scaled-water-level structure described above.
- Rights: read the DataCite record (cc-by-4.0, names the file) and matched the local archive md5 against the Zenodo-listed md5 from the archived record page.
- Novelty: `novelty.py --url <zip> --terms ucerf3 ucerf opensha "rupture rate" wgcep "fault system solution" "grand inversion"` found no recipe, registry or downstream matches. `--type earthquake_rupture_rate_forecast --archive opensha` returned 0/0/0. `--vocabulary` shows the nearest type is `seismic_event_catalog`, which is observed catalogs.
- Scripts: no credentials. build.sh uses only the local archive. download.sh is curl-only and resumable, with size, SHA-256, central-directory hash and member-CRC pins.
