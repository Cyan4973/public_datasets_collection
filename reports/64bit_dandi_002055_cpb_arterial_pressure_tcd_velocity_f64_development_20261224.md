# DANDI:002055 intraoperative radial arterial blood pressure float64 development

## Outcome

Accepted `dandi_002055_cpb_arterial_pressure_tcd_velocity_f64` from DANDI:002055, "Ultralow frequency vaso-oscillations in human cerebral arteries occur independently from Mayer waves" (Duckworth, 2026; draft version, pinned per asset).

The recipe emits one primary series:

- `abp_radial_artery_pressure_mmhg_f64`: intraoperative radial-artery blood pressure in mmHg, recorded at 240 Hz in cardiac-surgery patients before, during and after cardiopulmonary bypass (CPB).

The co-recorded transcranial-Doppler MCA velocity (`TCDtrace`) is validated structurally but not emitted. Strict v2 measured it as a clone of `usgs_nwis_dissolved_oxygen_daily:usgs_dissolved_oxygen_f64` (fdist 0.136, d_bf 0.036). The dataset id still contains `tcd_velocity` because the candidate id was fixed. The id is therefore misleading, but this cannot be changed inside the recipe, and the manifest and README both document it.

This is the first invasive arterial-pressure family at 64-bit. The only other ABP families are `physionet_mimic3wdb_abp_i8` (local) and `mimic3wdb_abp_fmt80_i8` (downstream). Both are 8-bit WFDB format-80 codes from ICU bedside monitors: a different source, width and lattice.

## Source and rights

- Source: DANDI Archive dandiset 002055, 202 NWB 2.11 assets (614,374,112 bytes) from 16 subjects, one file per 5-minute session segment.
- License: the version metadata declares `"license": ["spdx:CC-BY-4.0"]` with access `dandi:OpenAccess`. The dandiset endpoint reports `embargo_status: OPEN`. I confirmed both live on 2026-12-24.
- Pinning: there is no published version, so each of the 187 kept assets is pinned in `segments.tsv` by asset_id, path, size, dandi-etag, sha2-256 and content-addressed S3 blob URL. download.sh and build.sh fail on any drift of a kept asset. Precedent: `dandi_002181` was accepted from a draft.
- Safety: de-identified human clinical physiology, flagged sensitive and personal in the manifest. Only waveform values are emitted; age and sex are never read. This follows the accepted PhysioNet clinical recipes (`physionet_mimic3wdb_abp_i8`, `physionet_charis_icp_i16`, `physionet_cves_hut_tcd_mca_velocity_i16`).

## Shape and conversion

Each natural record is one published DANDI session-segment NWB file. A sample is that file's entire `/acquisition/ABPTrace/data` array: a 1-D, contiguous, unfiltered `H5T_IEEE_F64LE` dataset with unit `mmHg`, conversion 1.0, offset 0.0 and resolution -1. It is copied byte for byte (data address 152,720 in the files checked).

The HDF5 walk uses the accepted pure-stdlib `nwb_hdf5.py` reader, imported from `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`. Any layout deviation is fatal. Timestamps must equal i/240 s.

Values are two-decimal doubles on a ~0.2 mmHg step, mostly held in pairs (an effective update rate of about 120 Hz, sampled at 240 Hz). This is the publisher's native float64 representation: at most 9.7% of values are float32-exact, and no integer-code form is published.

Pinned exclusions, never downloaded:

- all 14 sub-14 files: 300 Hz, ABP on a 0.01 mmHg lattice, a different regime;
- `sub-12_ses-PreCPB-914400`: it overlaps PreCPB-885600 by 43,201 rows.

The value policy (lattice, degeneracy, off-grid share, artifact share, flatline, duplicates) excluded nothing.

## Accepted output

- Source assets: 202. Kept: 187. Excluded by the pinned selection: 15. Excluded by the value policy: 0.
- Patients: 15, contributing 3-28 segments each.
- Sessions: OnCPB 121, PostCPB 33, PreCPB 27, NoCPB 6.
- Primary samples: 187
- Primary values: 13,478,586
- Primary bytes: 107,828,688
- Sample size: minimum 51,841 values, median 72,001, maximum 95,041
- Distinct values per sample: 28-690, median 148. Longest held run: 8-64. Top-value share: at most 9.4%.
- Anomalies kept in place and counted in the index:
  - 9 samples with flush or zeroing excursions, at most 172 values, extremes -155.6 and 299.2 mmHg;
  - 13 samples with off-grid interpolation fills, at most 240 values.
- Download: 569,206,592 bytes of whole NWB files (5.3x the emitted bytes), so that every DANDI sha2-256 can be checked.
- Strict v2: verdict OK. best_bf 45.47 (`zl.tokenize_numeric_sorted`), gap_pct +13.32, nearest `usgs_nwis_ph_daily:usgs_ph_f64` at fdist 0.194. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings. It reports 187 samples, 13,478,586 values, 107,828,688 bytes and a median of 72,001.
- `bash staging/<id>/verify.sh`, run myself: the self-test passes, then `verify ok: 187 files, 0 series samples excluded, 107828688 primary bytes`.
- build.sh and verify.sh use local files only; curl appears only in download.sh. I grepped the scripts and found no credentials.
- Bytes, with stdlib `struct` on six spread samples:
  - Pulsatile pressure in PreCPB and PostCPB, flat pump-flow pressure in OnCPB, all on the 0.2 two-decimal lattice.
  - Run-length histograms are dominated by length-2 holds.
  - Exponents fall in the 16-256 range.
  - Index min, max and gap_mode agree with these readings.
- Source cross-check without the shared reader: one sample's 576,008 bytes are byte-identical to the source NWB at offset 152,720. The file contains the strings `Radial artery blood pressure` / `mmHg` (ABP) next to `MCA blood velocity` / `cm/s` (TCD).
- Lattice homogeneity: the on-grid distinct values near 60-62 mmHg are identical in all 15 kept subjects. The union's sorted-distinct gaps are 0.20 (695) and 0.19/0.21 (108).
- Boundaries: consecutive segments of a subject share exactly one boundary sample (102 pairs). There are no longer overlaps and no duplicate payloads.
- Rights: I queried the live DANDI version and dandiset API (CC-BY-4.0, OpenAccess, embargo OPEN, 202 assets, draft modified 2026-12-14).
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive`; `--vocabulary` for pressure-related types. `--url` crashes on an unrelated malformed manifest URL (tool bug).
  - No 002055 recipe, registry row or downstream family exists.
  - ABP exists only at 8-bit, so the honest label is `new_content_same_modality`.
- Caveats recorded:
  - the misleading `tcd_velocity` in the fixed dataset id;
  - correlated segments within each of the 15 patients;
  - draft provenance, mitigated by per-asset pins;
  - 5.3x download overhead.
