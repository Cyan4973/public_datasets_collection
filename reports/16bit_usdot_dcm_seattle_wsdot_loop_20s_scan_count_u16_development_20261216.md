# WSDOT I-5 loop-detector 20-s occupancy scan count uint16 development

## Outcome

Accepted `usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16`: raw 20-second occupancy scan counts from WSDOT general-purpose mainline inductive-loop detectors on I-5 around Seattle. Each count is the number of 1/60-s scans, out of 1,200 per interval, during which the loop was occupied. The recipe took two repair cycles:
- **Repair 1** removed the 21-/7-scan coarse-lattice loops 1318, 1172 and two days of 456. It also removed loop 1162, a lane-5 partial copy of lane-4 loop 1161.
- **Repair 2** added a pinned, lattice-agnostic dip-fraction test. It removed exactly the 53 loop-days of the ~11.5-scan lattice loops 1316, 1317, 1777 and 1778, and nothing else.

This is the first traffic-loop occupancy family in the local or downstream corpus at any width (`new_quantity`). The portal is already used by `dot_ngsim_freeway_vehicle_trajectory_xy_f64` (vehicle positions, a different quantity).

## Source and rights

- Source: USDOT ITS JPO Data Capture & Management test data set "Seattle 20 Second Freeway", data.transportation.gov blobby view `ixg2-6cni` (University of Washington TRAC, 2012; doi:10.21949/1504499).
- Archives used (all pinned by size, SHA-256 and central directory):
  - `2011-10-11_to_2011-10-25.zip`: 813,243,060 bytes, SHA-256 `69a7c258…d8f1b`, 15 Deflate64 daily CSVs.
  - `2011-10-26_to_2011-10-31.zip`: 325,487,542 bytes, SHA-256 `86d3fbb5…df0a`, 6 daily CSVs.
  - `CabinetsInfo_and_LoopsInfo.zip`: 29,347 bytes, SHA-256 `160fdb5a…56c8`.
- Licence: CC BY-SA 3.0 Unported. The view metadata declares `licenseId: CC_30_BY_SA` on the view that carries these attachments; download.sh re-checks it on every run.
- No personal data: per-lane loop aggregates only. The truck GPS breadcrumbs are not public and not used.

## Shape and conversion

- **Natural record**: one loop × one calendar day, i.e. the 4,320 consecutive 20-s rows of one LOOPID in one daily member CSV.
- **Conversion**: the published integer `scan_count` is written unchanged as little-endian uint16 in time order. There is no rescaling, imputation or correction factor. `volume` is not emitted.
- **Decoding**: build streams members with Info-ZIP `unzip -p` (USE_DEFLATE64 is checked). Verify re-decodes every member with the pure-Python Deflate64 decoder copied verbatim from `nist_ammt_overhang_x16_meltpool_camera_u8`, checking size and CRC-32.
- **Loop selection**: the 1,069 loops in LoopsInfo with LOOPTYPE main, Type main and isHOV 0.
- **Per loop-day QC** (thresholds pinned in `scripts/pins.py`):
  - a complete 20-s grid with `has_data` = 1 on every row;
  - values 0..1200 (values above 1200 mean a documented malfunction);
  - flags 0-3 only, with at most 43 soft-flagged rows (a documented deviation from the screener's flag == 0);
  - fill < 80%, no stuck run of one non-zero value for 1 h, at least 64 distinct values;
  - multiple-of-3 share ≤ 0.5, which keeps the 60 Hz class and excludes the lattice-3 class;
  - coarse-lattice tests: mult-21 share ≤ 0.10, mod-7 {0, 1} share ≤ 0.50, and dip fraction ≤ 0.30;
  - no byte-identical copy of a lower LOOPID, and no same-cabinet/direction partial copy with share > 0.20.

## Accepted output

| item | value |
|---|---|
| primary samples | 6,651 |
| primary values | 28,732,320 |
| primary bytes | 57,464,640 (8,640 bytes per sample) |
| distinct loops | 459 |
| days with samples | 16 of 21 |
| directions | N 3,444 / S 3,207 |
| lanes 1-6 | 1,786 / 1,771 / 1,642 / 1,305 / 118 / 29 |

- **Days with no samples**: 2011-10-13, -19, -20, -25 and -28. On each, a system-wide has_data outage marks every loop no_data.
- **Value range**: overall maximum 1200. The median sample maximum is 391, and 80.1% of samples exceed 255.
- **Evaluated loop-days**: 21,740, of which 30.6% are kept. Rejections:
  - no_data 5,184
  - flag_share 4,071
  - lattice3_class 2,694
  - hard_flag 2,320
  - out_of_range 535
  - low_distinct 188
  - coarse_lattice 81 (28 from the 21-/7-scan tests, 53 from the dip test)
  - fill 7
  - near_duplicate 7
  - time_grid 2
  - absent 709
- **Dip fraction over kept loop-days** (0.05 bins): 5,538 / 583 / 44 / 446 / 40. The maximum is 0.234 (20111027, loop 1305).
- **Residual fine quantization, kept and disclosed**: 444 loop-days carry the fine comb (loops 2923-2961, one empty bin every about 6.8 values), and 86 carry isolated empty bins near the single-vehicle mode.
- **Aggregate SHA-256** of the samples in index order: `f711bd8bcac7b275661343c74fa75d272b9173d57eeadf17ae9104d8919d48c1`.
- **Strict v2**: OK. Best bf 2.2512 (zl.range_pack), production gap -2.9%. The nearest family is local `medrxiv_details_title_length` at fdist 0.1765, with d_bf 0.027, c_top3 0.076 and gap -7.32; it is not a clone. No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py` PASS, no warnings.
- Full `verify.sh` run by the judge (not `--quick`), 11m06s, exit 0. The selftest passes 21 cases. All 21 members were decoded with Deflate64 and CRC-checked, and the output reports "re-derivation ok samples=6651".
- build.sh and build.py use only local cached ZIPs. The build and verify paths contain no network calls, and the scripts contain no credentials.
- Byte inspection with stdlib struct over all 6,651 samples:
  - diurnal hourly profiles;
  - vehicle-occupancy modes at 13-14, 27-28 and about 42 scans;
  - saturation at 1199/1200 with runs of at most 5 intervals;
  - no duplicate SHA-256;
  - residue concentration for k = 2..40 at most 0.25 (median 0.14), and a 61..300 dip test at most 0.38, both on the disclosed comb loops only, so no coarse lattice remains;
  - zero-heavy samples (at most 0.69) are coherent low-volume lanes.
- build_stats.json confirms that the dip test removes exactly the 53 instructed loop-days (loops 1316, 1317, 1777, 1778; dip fraction 0.368-0.762) and that every other reason count is unchanged.
- The licence was re-fetched live from `api/views/ixg2-6cni.json`: CC_30_BY_SA, with the 15 attachments including the three pinned assetIds.
- Novelty:
  - `novelty.py --terms`: no loop-occupancy family.
  - `--type/--instrument/--archive`: 0/0/0.
  - A grep of the downstream numeric and transformer trees and the registry: no PeMS or loop family.
  - `novelty.py --url` crashes on an unrelated stored URL (Invalid IPv6 URL), so the URL was checked by grep: no hit.
- `deflate64.py` differs from the accepted precedent only in its provenance docstring.
