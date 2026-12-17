# IBL Brain-Wide Map steering-wheel encoder position float64 development

## Outcome

Accepted `ibl_bwm_wheel_encoder_position_rad_f64`. Each sample is the complete wheel angle vector (`_ibl_wheel.position`) of one International Brain Laboratory Brain-Wide Map Neuropixels session, in radians, one value per rotary-encoder transition. The vector is copied byte for byte from the published NPY as native little-endian IEEE-754 float64.

This is a new quantity for the corpus: a behavioural rotary-encoder angular position, recorded as an event-driven unit-step walk on a fixed float64 lattice. It is distinct from the accepted `dandi_ibl_bwm_spike_amplitudes_f64`, which holds neural spike amplitudes from a different archive (DANDI:000409). The two DANDI subjects (CSH_ZAD_001, DY_008) are excluded entirely.

## Source and rights

- Source: the AWS Open Data bucket `ibl-brain-wide-map-public`, top-level `alf/_ibl_wheel.position.<uuid>.npy` files only. The `alf/#YYYY-MM-DD#/` revision folders are ignored.
- Selection: discover.sh and select_sessions.py ran once on 2026-12-16 and listed 107,076 keys.
  - A session is eligible if it has exactly one top-level wheel file and an `alf/probe00/` folder. That gives 444 eligible sessions from about 140 subjects.
  - One session per subject is taken (earliest date, then lowest number).
  - 84 subjects are spread round-robin over the 12 labs, evenly spaced within each lab.
- Pinning: all 84 keys are pinned in `sources.tsv` by key, size and ETag. The 46 single-part ETags are also checked as MD5s.
- Downloaded: 670,244,248 B.
- License: CC BY 4.0. The AWS Open Data registry entry (`awslabs/open-data-registry/datasets/ibl-brain-wide-map.yaml`) states `License: CC-BY 4.0` for Resource ARN `arn:aws:s3:::ibl-brain-wide-map-public`, the exact bucket holding every pinned object. `download.sh` re-fetches the YAML and requires both strings on every run. Attribution: International Brain Laboratory et al.

## Shape and conversion

- Natural record: one session's complete `_ibl_wheel.position` NPY.
- Header checks: NPY v1, descr `<f8`, `fortran_order` False, shape `(N,)`, payload exactly 8·N bytes.
- Conversion: the payload is written unchanged. There is no division by q, rounding or cast, and native `-0.0` values (IBL's extractor negates a cumulative sum) are preserved.
- Excluded: timestamps and every other ALF dataset.
- Keep rule, applied identically in build and verify:
  - all values finite;
  - at least 99.9% of values on the lattice q = 2π/4096;
  - at least 99% of steps exactly ±1 tick;
  - fewer than 1% of steps are 0 ticks or more than 1 tick;
  - at least 1,000 values, and the series is not constant.
- Width: IBL publishes only this float64 radian product, with no integer tick file. The values are integer counts times 2π/4096, but they are not whole numbers, they use the full 52-bit mantissa, and only the zeros survive a float32 round trip. That matches accepted precedent (Allen NPX spike times on a clock lattice, DCDB 1e-6° tracks, NGSIM 0.001 ft), not the widened-code rejections (WMAP f32, GDP drifter f64).

## Accepted output

- Selected sessions: 84; kept: 84; dropped: 0
- Labs: 12. Sessions per lab: angelakilab 8, churchlandlab 8, churchlandlab_ucla 8, cortexlab 7, danlab 7, hausserlab 7, hoferlab 5, mainenlab 7, mrsicflogellab 6, steinmetzlab 7, wittenlab 7, zadorlab 7
- Distinct mice: 84. Session years: 2019 (3), 2020 (44), 2021 (14), 2022 (16), 2023 (7)
- Primary series: `wheel_position_rad_f64` (one series, no auxiliary)
- Primary values: 83,779,187
- Primary bytes: 670,233,496
- Sample size: minimum 227,571, median 939,518, maximum 3,178,693 values
- Unit-step fraction: 1.0 in every session (0 zero-steps, 0 multi-tick steps, 0 off-lattice values)
- Float32-exact fraction: 1.17e-5 in total, identical to the integral fraction. All of these are the zeros; 980 of them are `-0.0`.
- Strict v2: STRONG
  - nearest family: `tr_train:noaa_coops_8724580_key_west` at fdist 0.4368 (d_bf 3.07, c_top3 3.71, not a clone)
  - best_bf 297.6, top op `zl.tokenize_numeric_sorted`
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/ibl_bwm_wheel_encoder_position_rad_f64` gives PASS with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh`: `verify ok samples=84 bytes=670233496 dropped=0`, exit 0. Its re-derivation uses its own regex NPY header parser and struct, separate from build's code.
- **Local-only build:** build.sh, verify.sh and ibl_wheel.py contain no network calls. A credential grep of every script came back clean.
- **Bytes (8 samples across 8 labs, stdlib array/struct):**
  - Lattice residual is at most 3e-11 ticks, which is IBL's own computation order and not a local regeneration.
  - Steps are only ±1.
  - Same-sign runs average 40 to 77 steps and reach up to 8,016.
  - Tick spans reach -252,668..+280,084.
  - Mantissa trailing zeros follow a geometric distribution (about 50% have 0), so no low bits are hollow.
  - Each sample equals its file minus the 128-byte NPY header: 84 × 128 = 10,752 B accounts for the whole download-to-output gap.
- **Uniqueness:** SHA-256, key, UUID and subject are unique across all 84 samples.
- **Homogeneity:** net drift direction is mixed within every lab, so it is behavioural and not a rig polarity split. One unit, one lattice, one extraction process.
- **Rights:** I read the fetched registry YAML: `License: CC-BY 4.0` and the bucket ARN are both present.
- **Novelty:**
  - `novelty.py --terms`, `--vocabulary` and `--type/--instrument/--archive` found no wheel or rotary-encoder position family locally, in the registry, in the ledger or downstream (`le-u64` has `ibl_unit_spike_amplitudes_uv_f64`, a different quantity).
  - `novelty.py --url` crashes in the tool itself (urlparse "Invalid IPv6 URL" on another recipe's URL), so I grepped datasets/ and staging/ for the bucket and IBL paths instead. The only other hit is the draft `ibl_bwm_npx1_ap_raw_chunk_i16`: raw AP voltage, 16-bit, a different quantity.
- **Minor, non-blocking:** the README says the per-session float32-exact range is "1e-6 to 4.3e-5", but the index shows 0.0 to 6.02e-5. The total (1.17e-5) and the per-sample index and ingest_stats values are correct.
