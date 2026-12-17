# BGEP moored upward-looking sonar sea-ice draft uint16 development

## Outcome

Accepted `arcticdata_bgep_uls_ice_draft_cm_u16`: the full-deployment 2-second
sea-ice draft series from the upward-looking Ice Profiling Sonars (ASL IPS) on
the WHOI Beaufort Gyre Exploration Project moorings A, B, C and D. There is one
sample per mooring-year: 20 mooring-years from 2003-2012, two per deployment
year and five per mooring.

This is the first sea-ice draft family in the corpus at any width. The only
other sea-ice thickness candidate, the CryoSat-2 L2P f32, was rejected as a
byte-level clone. The nearest local families are unrelated
(`sea_ice_thermistor_chain_profile`, `sim_sea_ice_field`). Strict v2 measured
the series as STRONG: its nearest neighbour is
`noaa_hrrr_conus_sfc_cape_grib_codes_u16` at fdist 0.58 and d_bf 0.59. There
were no redundant, sibling, fill or interleave flags.

## Source and rights

- Source: NSF Arctic Data Center (DataONE member node), packages titled
  "Beaufort Gyre Exploration Project - Mooring X YYYY-YYYY".
- Data objects: 20 non-obsoleted `uls<YY><m>_draft.zip` objects, pinned by
  identifier, size and the SHA-256 from DataONE system metadata in
  `moorings.tsv`. Total 1,049,629,219 bytes.
- License: CC BY 4.0. Each of the 20 current DOI EMLs carries
  `<intellectualRights>` "This work is licensed under the Creative Commons
  Attribution 4.0 International License."
  - 19 EMLs list their own ZIP as an entity.
  - The 06d EML (`doi:10.18739/A28G6R`) has no entity list, but the 06d ZIP is
    `isDocumentedBy` that DOI and belongs to its resource map. The only other
    documenting record is an ISO 19115 record, which is obsoleted by the DOI
    EML.
- `download.sh` pins every EML by size and SHA-256 and re-checks the license
  sentence and the title.

## Shape and conversion

- Natural record: one mooring-year deployment file `uls<YY><m>_draft.dat`,
  inside a single-member deflate ZIP. Each file has two `%` header lines, then
  fixed 22-byte rows of `YYYYMMDD hhmmss d.dd`.
- Conversion: the draft text `I.FF` (metres on a 0.01 m lattice) becomes
  `I*100+FF` cm by digit concatenation. There is no float rounding.
  - Values are stored as raw little-endian uint16. The range 0..3045 cm needs
    about 12 bits, so uint16 is the smallest honest width.
  - Negative, NaN, sentinel, off-lattice or malformed drafts and header
    variants are fatal; none occurred.
- Time: timestamps are validated but not emitted. The 2,381 irregular steps
  are counted per sample in `samples.jsonl` and listed in `time_gaps.jsonl`.
  Values are kept in row order across gaps.
- Selection: 30 non-truncated 2003-2012 mooring-years are eligible; taking all
  would be about 935 MB. A balanced 20 is taken:
  - A: 03, 05, 08, 09, 11
  - B: 04, 07, 10, 11, 12
  - C: 03, 04, 05, 06, 07 (every C deployment)
  - D: 06, 08, 09, 10, 12
- Exclusions: `uls05b` (a 22-day truncation) and the 2013+ deployments
  (changed packaging, cadence unverified).
- Known caveat: in 2003-2005, open water is published as a small noise floor
  (1-14 cm) rather than exact 0. In `uls03a`, 47-58% of Aug-Sep 2003 values
  are under 15 cm, against 0.0-0.2% exact zeros. From 2006, open water is
  exact 0. This is kept as published and documented in the README. Unit,
  lattice and ice signal are unchanged.

## Accepted output

- Primary samples: 20 (one per mooring-year)
- Primary values: 311,637,853
- Primary bytes: 623,275,706
- Sample size: 12,862,592 to 18,271,724 values (median 15,629,589)
- Value range: 0..3045 cm; 5 values above 3000 cm, all in `uls12b`
- Distinct values per sample: 1,536 to 2,703
- Zero fraction per sample: 0.09% (`uls03a`) to 25.5% (`uls08a`); 18,629,046
  zeros in total
- Irregular time steps: 2,381 in total, with no non-positive steps
- 20 distinct sample SHA-256 values

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself; exit 0. Every sample is byte-identical to
  the independent re-derivation, and the manifest totals match.
- **Bytes** (stdlib `array`, samples 03a, 04b, 06c, 08a, 12d, 10b, 11b and
  09d):
  - Lag-1 differences concentrate in ±1-5 cm, with 46-65% of lag-1 pairs
    equal.
  - Nonzero values in constant runs of 5 min or longer make up only 0.3-2.1%.
    The longest run is about 1.8 h.
  - Linear-ramp (interpolation) content is at most 0.007%.
  - The mode share is at most 0.255.
  - The 09d 50-s steps form one contiguous 25 h block; the 1 s and 3 s steps
    recur about every 2.8 days (clock corrections).
- **Rights:** I opened all 20 pinned EMLs. For 06d, I confirmed the
  ZIP-to-DOI link through Solr `isDocumentedBy` and that the alternate ISO
  record is obsoleted. No credentials in any script; no personal data in the
  samples.
- **Local-only build:** `build.sh` and `verify.sh` read only local ZIPs and
  make no network calls.
- **Novelty:** `novelty.py --terms`, `--type`/`--instrument`/`--archive` and
  `--vocabulary` found no comparable family. The `--url` mode crashes on an
  existing corpus URL (tool bug), so I grepped the manifests for the
  arcticdata.io host instead; the only hit is the unrelated 64-bit MOSAiC UAS
  recipe.
