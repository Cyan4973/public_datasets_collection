# US EPA Mercury and Air Toxics Standards (MATS) Hourly Emissions via Catalyst Cooperative PUDL (core_epamats__hourly_emissions, CC BY 4.0): Per-Unit Hourly Stack Mercury Mass from Hg CEMS and Sorbent-Trap Monitoring (hg_mass_lbs, lb), One Emissions-Unit-Year per Sample, Native Parquet DOUBLE Float64

- Candidate id: `pudl_epamats_hourly_unit_mercury_mass_lbs_f64`
- Width: float64
- Quantity: hg_mass_lbs: hourly mercury mass emitted (pounds) at a coal- or oil-fired electric generating unit, from the 40 CFR 63 Subpart UUUUU (MATS) monitoring systems: Hg CEMS or sorbent traps, combined with stack flow.
- Source: https://catalystcoop-pudl.readthedocs.io/en/latest/
- Resources: https://s3.us-west-2.amazonaws.com/pudl.catalyst.coop/stable/core_epamats__hourly_emissions.parquet
- License: CC-BY-4.0 (PUDL data); underlying EPA CAMPD MATS data are US federal public domain
- License evidence: https://github.com/catalyst-cooperative/pudl/blob/main/README.rst
- License quote: The PUDL data and documentation are published under the Creative Commons Attribution License v4.0 (CC-BY-4.0).
- Natural record: One EPA emissions unit (plant_id_epa + emissions_unit_id_epa) over one calendar year: up to 8,760 hourly hg_mass_lbs values in operating_datetime_utc order. Rows with null hg are not emitted, or are documented as gaps.
- Estimated samples: 4,000
- Estimated primary values: 24,000,000
- Estimated download bytes: 190,000,000
- Estimated primary bytes: 190,000,000
- Decode path: Range-fetch the parquet footer (1.16 MB thrift, 398 row groups of 100,000 rows). Then range-fetch only the hg_mass_lbs column chunks (174 MB in total) plus the plant_id_epa, emissions_unit_id_epa, year and operating_datetime_utc key chunks (about 12 MB), or take the whole 546 MB file. Pages are ZSTD (codec 6): decompress each page with the zstd CLI. PLAIN/dictionary DOUBLE decoding plus RLE definition levels already exist in the repo's pure-stdlib parquet readers (datasets/cern_colliderml_*/scripts/minipq.py, datasets/pudl_ferc_eqr_*/scripts/eqrpq.py; add the zstd codec). Group by unit-year, keep time order, write little-endian f64.
- Novelty kind: new_modality
- Measurement type: stack_mercury_emission_monitoring
- Instrument line: EPA 40 CFR 63 Subpart UUUUU (MATS) Hg CEMS / sorbent-trap stack monitoring at US coal- and oil-fired EGUs
- Archive collection: pudl_catalyst_coop_s3
- Novelty evidence: grep for mats, mercury and epamats in attempts/dataset_status.tsv and pipeline/candidates.tsv found nothing relevant. The only EPA CEMS recipe is epa_campd_hourly_unit_gross_load_mw_u16, which reads the Part 75 hourly emissions bulk files (gross load only, 16 bit). MATS is a separate EPA program with its own CAMPD file series and a different measured species (stack mercury), and here it is a separate PUDL table. No vocabulary type covers stack mercury or air-toxics emission monitoring. The accepted PUDL recipe is FERC EQR (electricity transactions), an unrelated table.
- Homogeneity: One quantity (lb Hg per operating hour) and one cadence (hourly) from one regulatory monitoring program across all units. Values are tiny positives (probe range 0 to 0.069 lb/h), smooth within a unit's operating run, with step changes at sorbent-trap pair boundaries. Exact zeros appear only when operating time is zero. The rows mix 'measured' and substitute/calculated hours (hg_mass_measurement_code). Keep them all with a documented policy, or restrict to measured hours. The rate columns are excluded because hg_input_rate mixes 2-decimal reported values with 10-digit computed ratios, which is a different regime.
- Risks: (1) Strict v2: decimal-text-derived f64 with 3-8 significant digits might sit near other decimal f64 families (pubchem mass, NADAC). The raw zlib ratio is only 1.11, though the value scale and run structure differ. (2) The stable/ object is replaced on each PUDL release (ETag 09bb6ea51a8c1b2b53bcbbc6490f53ca-11 on 2026-12-09). Pin a versioned PUDL path or the size+ETag. (3) ZSTD pages need the zstd CLI (present at /usr/bin/zstd). (4) Some unit-years are short (partial operation); apply a minimum of 1,000 values per sample.
- Probe evidence: HEAD returned Content-Length 545,809,769 (Last-Modified 2026-12-09). A 2 MB tail range GET parsed with minipq gave 39,778,440 rows and 398 row groups. Schema: hg_mass_lbs DOUBLE (174.3 MB compressed), hg_input_rate_lb_per_tbtu DOUBLE, hg_output_rate_lb_per_gwh DOUBLE, heat_content_mmbtu DOUBLE, gross_load_mw DOUBLE, operating_datetime_utc INT64 µs, codec ZSTD. Row group 200 (year 2020, 23 plants, sorted by plant then time; 99.95% of timestamps increase): hg_mass_lbs had 60,866 non-null, 1,071 zeros, 57,709 distinct, range 0-0.06936. Only the zeros were float32-exact. Samples: 0.00158, 0.0015958, 0.0021526, 0.00226575. Row groups 0 and 397 cover 2015-2016 and 2026.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_014146_745356.jsonl`).
