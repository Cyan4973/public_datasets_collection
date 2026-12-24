# EA Hydrology logged groundwater head int32 development

## Outcome

Accepted `ea_hydrology_gw_logger_head_maod_mm_i32` after one repair cycle.

This is the first 32-bit groundwater-head logger family. The same modality exists only at 16 bits, in `bro_gld_groundwater_level_logger_mm_i16`: Dutch BRO heads relative to NAP, which fit in int16. This recipe is a different agency, datum (Ordnance Datum Newlyn) and set of aquifers (mainly Chalk, plus Upper Greensand, oolitic limestones, Pleistocene sands and gravels). Its heads of 65.6 to 214.2 m need 32 bits.

The first review found a lattice defect: 26.7% of values were multiples of 10 mm, because 10 mm and 5 mm logger eras were mixed into the samples. The repair excludes, whole, every measure that has any index-aligned 168-value week block made only of multiples of 5 mm. It also adds an hourly-cadence rule.

## Source and rights

- Source: Environment Agency (England) Hydrology API v2.1.1, `https://environment.data.gov.uk/hydrology/`, anonymous and keyless.
- Material: `<guid>-gw-logged-i-subdaily-mAOD-qualified` measures, the qualified sub-daily pressure-logger groundwater level in boreholes, in mAOD.
- Endpoint: `readings.csv?_limit=2000000&max-date=2026-12-01&_projection=dateTime,value,quality`, with recursive date-window halving on gateway timeouts.
- Selection: `discovery_selection.tsv` pins 371 measures at stations with datum >= 80 m (sha256 `2fc86925…`), drawn from the 1,084 logged measures and 3,617 stations listed on 2026-12-24. `measures.tsv` is its first 124 rows (sha256 `93f9216f…`). The EA service began answering HTTP 403 to this client after those 124 were fetched, so the scope was frozen there.
- Download on disk: 125,190,498 bytes, of which 119,383,705 are gzip window bodies (165 windows, 32,243,566 rows).
- License: Open Government Licence v3.0. Every API response, including both stored listings, carries `"licenseName":"OGL 3"`, and `download.sh` fails if that block is missing. The EA Hydrology reference page states that all content is available under OGL v3.0.
- Attribution: "Contains Environment Agency information (c) Environment Agency and/or database right."

## Shape and conversion

Each natural record is one measure: one logger series of one borehole over its complete published history before 2026-12-01.

Row rules:
- Rows with an empty value are dropped.
- Rows whose quality is not Good, Estimated or Unchecked are dropped. This covers Suspect, Missing and blank.
- Rows not timed exactly on the hour (HH:00:00) are dropped, so 15-minute eras keep one reading in four.
- Dropped rows become gaps and are never filled.

Each kept value is converted exactly from decimal metres to integer millimetres (x1000) and stored as little-endian int32 in dateTime order.

Whole-measure exclusions (never clipping, rounding or rescaling):
- any sub-millimetre value
- a duplicate timestamp
- fewer than 10,000 kept values
- any value below 65,536 mm (width honesty)
- fewer than 100 distinct values
- a mode share above 50%
- any 168-value block made only of multiples of 5 mm (`coarse_lattice_segment`)
- fewer than 50% exact 3600 s steps (`non_hourly_cadence`)
- copies: 50% or more identical midnight readings with an already retained measure

## Accepted output

- Measures pinned and downloaded: 124
- Rejected: 37 `coarse_lattice_segment`, 34 `min_below_65536`, 2 `no_kept_values`, 2 `too_few_values`, 0 `non_hourly_cadence`, 0 copies
- Primary samples: 49
- Primary values: 5,322,744
- Primary bytes: 21,290,976
- Minimum sample: 18,537 values
- Median sample: 79,893 values
- Maximum sample: 262,523 values
- Value range: 65,590 to 214,178 mm
- Data span: 1975-01-22 to 2026-11-30
- Kept quality: Good 4,488,658; Unchecked 547,849; Estimated 286,237
- Per-sample multiple-of-10 share: 0.092 to 0.448 (0.105 overall)
- Exact hourly steps: 99.2 to 100%
- Aggregate decoded SHA-256 (index order): `83e261b967c3879db87d597b3dcdfca7c74703594a224dd333cfa9365604a2f0`
- Strict v2: OK. Nearest family is `earthscope_4p_mt_magnetic_field_counts_i32` (vertical LFZ) at fdist 0.21, d_bf 0.22, c_top3 0.31. best_bf 10.58 (zl.delta_int), gap -3.85%. No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it printed OK (35 s). It uses an independent string-arithmetic parser, checks the window chain and sha256 against DONE.json, re-applies all rules (including coarse-lattice and cadence) and the copy rule, compares the decision table, and compares all 49 samples byte for byte. It also asserts that no coarse block remains and that the gcd of nonzero steps is 1 on the emitted bytes.
- **Local-only build:** no network code in `build.py` or `verify.py`.
- **Bytes:** I read all 49 samples with `struct`.
  - Ranges, distinct counts and mode shares are plausible.
  - The gcd of nonzero steps is 1 everywhere.
  - Only 0 to 6% of nonzero steps are multiples of 10, which is the signature of a 1 mm lattice.
  - A sliding-window search found residual cm-quantized steps on a drifting mm offset, which the all-multiples-of-5 rule cannot see, in only 1,370 values (0.026%): 2123e3d3_SU38_38B in 2006 and the first 1975 week of 3f08b6e8. That is negligible.
  - Linear infill ramps total 0.03%.
  - There are 333 hourly steps over 1 m. Most cross gaps or are published spikes. 2b1257fe_SU28_65B has one-hour dips of -12.8 m and -22.4 m. 1a4e369e has a noisy 2007-08 era flagged Unchecked. 4daa2a47, a high Chalk borehole, has Good-quality jumps of about 1 m per hour in 2023-26. All are retained as published and covered by the README caveats.
- **Raw CSV vs bytes:** exact match on 5296be5a and 2123e3d3_SU38_38B.
- **Card discrepancy:** the card's "813,294 rows" for 5296be5a is a scout mislabel. The builder's default-view probe of the same measure returned the same 220,739 rows as the projected body.
- **Same-station measures:** distinct boreholes, not copies. The closest pair, 5566GW/5567GW, has an offset of 109±92 mm and 119 identical values out of 78k.
- **Rights:** confirmed from the meta block of the stored listings and the EA reference page.
- **Novelty:** no environment.data.gov.uk host in any accepted recipe, the registry or the ledger. `novelty.py --url` crashed in its corpus URL parser, so I grepped instead. The only same-type family is BRO GLD (16-bit). There is no downstream 32-bit groundwater family.
- **Open limitations, documented in the README:**
  - The scope is 124 of 371 pinned measures because of the EA's 403 block.
  - The EA revises its data, so window hashes are local integrity records rather than cross-run pins.
  - Estimated (EA infill) and Unchecked readings are kept and counted.
