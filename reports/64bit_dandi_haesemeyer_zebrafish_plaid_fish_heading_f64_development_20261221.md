# DANDI:000485 + 000888 larval zebrafish fish-heading float64 development

## Outcome

Accepted `dandi_haesemeyer_zebrafish_plaid_fish_heading_f64` from the published, immutable DANDI versions 0.241014.2127 of DANDI:000485 "Thermal Plaid Experiments" (shallow gradients) and DANDI:000888 "Thermal Plaid Experiments - steep gradients", both from the Haesemeyer lab.

Each sample is one free-swimming session. It holds the absolute body heading of one 5–7 dpf larval zebrafish in radians, one value per 250 Hz tracking-camera frame, about 50 minutes per session. The corpus already has behavioural kinematics (whisker base angle in `dandi_000013_whisker_base_angle_f64`, fly kinematics, the IBL wheel), so this is a new quantity in a known modality. What is new is the shape: a heading held between bouts, built from pixel-lattice angles.

## Source and rights

- Source: DANDI Archive S3 blobs named in each asset's `contentUrl`, all 37 + 52 NWB files, about 3.13 GB in total.
- Fetched: about 262 MB of HTTP byte ranges. That covers 2,343 HDF5 metadata blocks of 4 KiB plus 244 chunk runs for the heading data and the timestamps. Every 206 response is checked against the pinned total size and ETag.
- License: CC BY 4.0. Both version records declare `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`, and every asset reports OpenAccess. `download.sh` re-checks all of this on each run.
- Citations (verbatim): Haesemeyer, Martin (2024), doi:10.48324/dandi.000485/0.241014.2127; Anderson, Lindsay; Haesemeyer, Martin (2024), doi:10.48324/dandi.000888/0.241014.2127.

## Shape and conversion

- **Natural record:** one NWB session file, which holds one fish. Each file has one `/processing/Recorded behavior data/Heading/Fish heading/data` dataset: H5T_IEEE_F64LE, shape (N,1), chunked (C,1) with C between 2930 and 2935, deflate level 4, 256 chunks.
- **Reader:** the accepted pure-stdlib `nwb_hdf5.py`, code unchanged. It walks superblock v0, v1 object headers, symbol-table groups and the v1 chunk B-tree.
- **Pinned layout:** the reader requires CompassDirection/SpatialSeries, the description 'Absolute fish heading in radians.', unit radians, conversion 1.0, no offset, and a complete chunk grid.
- **Decoding:** chunks are inflated, joined in element order, and the final chunk is cut to N mod C rows. Values are written unchanged as LE float64, with no rescaling, unwrapping or filling.
- **Tracking gaps:** NaN with bit pattern 0x7FF8000000000000, kept in place so samples stay frame-aligned. This follows the `dandi_000013` and `dandi_000678` precedent. Each session begins with a 30,002–31,871-frame pre-tracking NaN run.
- **Guards:** inventory, build and verify all stop on any other NaN bit pattern, ±Inf, a finite value outside [0, 2π), a NaN share above 0.50, fewer than 1,000 distinct finite values, a duplicate sample, or a timestamp clock off its 4 ms step.
- **Excluded:** Chamber position (interleaved x/y on a 1/8-mm lattice), Cumulative tail angle, experimental info, the replay sets 000486/000889, and the two-lane Haesemeyer rig sets.

## Accepted output

- Samples: 89 (000485: 37, 000888: 52), from 89 distinct subjects
- Primary values: 66,788,312 float64, 534,306,496 bytes
- Sample size: 750,042 to 751,292 values, median 750,366
- Finite range: 0.0 to 6.283107383077819 rad
- NaN: 4,925,010 (7.37%); per session 4.08–25.92%, median 6.33%; longest gap 63,492 frames
- float32-exact finite values: 297,938 (all exactly 0.0)
- Distinct finite values per session: 4,544 to 38,890, median 27,803
- Values repeating the previous frame: 40,578,642
- Timestamps: exact 4 ms frame clock, 0 irregular steps
- Aggregate SHA-256: `5edf214b2b8244b6728c4db5ed0caac45e268d895b4268d3b9712e2c809ba6d0`
- Strict v2 (full build): verdict OK.
  - Own best ratio 9.76 (`zl.tokenize_numeric_sorted`), production gap −7.72%.
  - Nearest family: `cdaweb_reach_iridium_dosimeter_dose_rate_f64` flavor x, fdist 0.288, d_bf 0.63.
  - No redundant series, siblings, fill or interleave warnings.

## Judge checks

- **Gate:** re-ran `gate.py`: PASS. The 52% NaN warning comes from the gate's head-plus-middle slice reader: each head slice falls inside the ≥30,002-frame leading NaN run. Over the whole output the NaN share is 7.37%.
- **Verify:** re-ran `verify.sh`: exit 0. It ran the self-test, then independently walked, inflated and applied the policy to all 89 sessions, compared them byte for byte, recomputed the index and matched the aggregate hash. `build.sh` uses only cached local files; no Python script imports anything network-capable. `nwb_hdf5.py` differs from the accepted `dandi_000678` copy only in its docstring.
- **Bytes**, inspected with `struct` on 6 samples (both dandisets, the highest-NaN session, the lowest-diversity session):
  - Values are angles in [0, 2π) with near-uniform octant occupancy.
  - The only NaN pattern is canonical; no Inf, no −0.
  - 31–67% of finite values are exact atan2 of small integer pairs (π/4 = 0x3FE921FB54442D18). The rest are off-lattice. No integer code is stored, so this is native tracker output, not widening.
  - Session Plaid-warm-30 (4,544 distinct values) is a mostly immobile fish flickering among a few lattice angles: genuine upstream data, kept.
- **Rights:** live API probe of both versions confirmed spdx:CC-BY-4.0, OpenAccess and the verbatim citations; 000485 is OPEN, not embargoed. Cached asset metadata shows one participant per asset in both dandisets, so 000888's '104 subjects' summary is not two fish per file. No credentials in any script.
- **Novelty:**
  - `novelty.py --url` crashes on every URL ('Invalid IPv6 URL', a tool bug); a manual manifest grep finds no reference to dandisets 000485 or 000888.
  - `--terms` matches only the 32-bit zebrafish calcium recipe.
  - Type, instrument and archive queries each return 0.
  - The vocabulary shows related kinematics families, hence new_quantity.
- **Homogeneity:** same rig, tracker, unit, clock and layout; the shallow and steep sets differ only in the stimulus, and per-dandiset statistics are close.
- **Points weighed:**
  - The NaN cap was raised from 0.25 to 0.50 after the inventory. It is a degenerate-sample guard, not a selection filter, since no session is dropped. The worst session still has about 556k finite frames.
  - The leading NaN runs are native and documented.
