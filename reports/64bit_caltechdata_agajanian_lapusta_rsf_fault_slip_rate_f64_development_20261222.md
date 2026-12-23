# Agajanian & Lapusta 2025 rate-and-state fault slip-rate float64 development

## Outcome

Accepted `caltechdata_agajanian_lapusta_rsf_fault_slip_rate_f64`. The recipe collects the fault slip-rate field `vdat` from the long-term 2D rate-and-state earthquake-sequence simulations of Agajanian & Lapusta (JGR: Solid Earth, 2025). It is the first earthquake-cycle / fault-friction simulation family in the corpus at any width. The novelty is a new quantity inside the existing simulated-physics-field modality; it is not a new modality.

## Source and rights

- Source: CaltechDATA record `0dxnv-ax608`, DOI `10.22002/0dxnv-ax608`, published 2025-11-25, revision 10.
- Single file: `supershear_transition.zip`, 9,600,978,323 bytes, md5 `ae8cf84ba8a0ca392f18206a9ba67312`, ETag `"b6f6eee183be9a565d56177d001fcf5d-1832"`.
- License: CC0 1.0. The record API gives `metadata.rights = [cc0-1.0]` and `access.files = public` for the record's single file.
- `download.sh` re-checks the rights, DOI, creators (Agajanian, Lapusta), archive size and md5 on every run.

## Shape and conversion

- **Fetching.** The archive is never downloaded whole. The recipe range-fetches:
  - the 68,063-byte zip64 central directory, whose 565 entries are checked against the 39 pinned members;
  - 39 member ranges, 187,381,325 bytes in total. Each range is validated by 206, exact Content-Range, ETag, Last-Modified and length, then inflated and CRC-32 checked.
- **Decoding.** A pure-stdlib MAT v5 reader inflates the miCOMPRESSED elements and selects the variable `vdat` by name. It must be a real double array stored as miDOUBLE, with the pinned dims.
- **Output.** The bytes are written unchanged in MATLAB column-major order, so each snapshot's along-line profile is contiguous.
- **Natural record.** One `stn_data/sliprate_data_stn_<k>.mat` file per (case, station). There are 13 cases: main_cases reference/patch/more_vs, dynamics qd/hd/hhd, resolution 50/75/150, and supp a22/a24/amb6/b10. Each has 3 horizontal station lines.
- **Excluded sample.** `dynamics/qd` station 3 is downloaded but not emitted. With no symmetry breaking, it is a near-copy of station 2 (log10 r = 1.00).
- **Not emitted:** `t`, `ndt`, `x`, the slip and stress station files, and the 2D event stress snapshots.

## Accepted output

- Samples: 38, one series `rsf_fault_slip_rate_vdat_f64`, little-endian IEEE-754 float64.
- Primary values: 27,788,800.
- Primary bytes: 222,310,400.
- Sample dims: 1024 × 506–890 for 33 files, 512 × 681 for res/50, 2048 × 778 for res/150.
- Sample size: minimum 348,672 values, median 684,032, maximum 1,593,344.
- Value range: 3.1e-42 to 14.45 m/s. All values are finite and positive, with 11 significant digits. None is exactly representable as float32.
- Distribution: multi-modal log10 histogram.
  - 70–80% of values lie in 1e-10..1e-9 m/s (creep near the plate rate).
  - The centre-line station-1 samples carry a locked mass near 1e-22..1e-20.
  - A rupture tail reaches 1e1.
- Repeated value: only the exact plate rate 1e-9, which fills the prescribed loading rows at both line ends. It is 10.0% of each sample, or 32.5% for res/75 and res/150. The distinct fraction is 0.67–0.90.
- Strict v2: OK. best_bf 1.596, transformer gap -1.67%. The nearest family is `geoschem_gc1470_fullchem_restart_species_f64` at fdist 0.353 (d_bf 0.19, c_top3 0.24), which is not a clone. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I re-ran `verify.sh` and it succeeded: an independent reader re-decodes all 38 members, compares the bytes, recomputes the statistics and checks the manifest totals.
- **Download log.** The driver's download log shows `record ok`, `tail ok` (39 pinned members match) and 39 fetched members.
- **Offline build.** `build.sh` reads only local MAT files and runs a synthetic zip64/MAT self-test first.
- **Rights.** I fetched the record JSON myself: CC0, public files, and the size and md5 match the pins. No credentials or personal data appear anywhere.
- **Byte inspection with struct, all 38 samples:**
  - 0 float32-exact values in 200k per sample.
  - 100% of probed values survive a `%.10e` round trip.
  - Plate-rate rows are contiguous at both ends of the line (for example rows 0–51 and 973–1023), consistent with a prescribed loading boundary.
  - No duplicate snapshot columns, and 0% of non-plate values repeat between adjacent snapshots.
  - No pair of samples shares more than 1% of their non-plate value sets.
  - I reproduced the station correlations: 2 vs 3 log10 r = 0.71–0.85 (mean |diff| 0.30–0.56 decades); 1 vs 2 r = 0.49–0.61.
- **Novelty searches:**
  - `novelty.py --terms` finds nothing outside this candidate. Broader terms match only unrelated catalogs, ShakeMap and CPT friction.
  - `--type/--instrument/--archive` returns 0/0/0.
  - The vocabulary's only earthquake simulation is UCERF3 rupture rates.
  - `novelty.py --url` crashes on a pre-existing manifest URL (urlparse IPv6 ValueError). This is a tool bug, so I grepped for the host and DOI instead: no hits.
- **Labels and documentation:**
  - The card's `new_modality` is relabelled `new_quantity`.
  - The manifest's `semantic_meaning` gives the range as "~1e-28 to ~10 m/s"; the realized range is 3e-42 to 14.5 m/s. This is a cosmetic documentation imprecision and not grounds for repair.
