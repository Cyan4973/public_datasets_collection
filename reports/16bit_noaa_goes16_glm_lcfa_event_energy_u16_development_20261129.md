# GOES-16 GLM LCFA per-event radiant energy uint16 development

## Outcome

Accepted `noaa_goes16_glm_lcfa_event_energy_u16`, the first lightning family in the corpus. Each sample is the complete `event_energy` vector of one 20-second GOES-16 Geostationary Lightning Mapper (GLM) L2 Lightning Cluster Filter Algorithm (LCFA) file, holding the stored 16-bit packed codes in file order.

This family is distinct from the existing GOES material:
- `mpc_goes18_abi_cmi_c13_fulldisk_u16` is a 2-D ABI infrared brightness-temperature raster.
- `noaa_goes16_xrs_1s_flux_f32` is a dense solar X-ray flux time series.

This recipe holds variable-length, heavy-tailed per-detection optical energy codes. The measured breadth is OK: the nearest family is `downstream:uniprot_length_u16` at distance 0.0838.

## Source and rights

- Source: NOAA Open Data Dissemination bucket `noaa-goes16`, prefix `GLM-L2-LCFA/2024/{140,141}/{HH}/`, anonymous HTTPS.
- Product: GOES-R GLM L2 "Lightning Detections: Events, Groups, and Flashes", operational (OE), platform G16, instrument FM1. NCEI collection gov.noaa.ncdc:C01527, doi:10.7289/V5KH0KK6.
- Scope: the 4,320 twenty-second start slots from s20241401700000 to s20241411659400.
  - One slot, s20241410321400, is absent upstream, which leaves 4,319 files and 2,137,521,948 bytes.
  - Every file's size and MD5 is pinned in `scripts/inventory.tsv`, whose sha256 is `8be5e1cb26423ca7da7f7efc1ba73cdf62d17897b35e08f22adae8b67eddc9fa`.
- License: the AWS Registry of Open Data entry `noaa-goes.yaml` covers `arn:aws:s3:::noaa-goes16`. It states that "NOAA data disseminated through NODD are open to the public and can be used as desired". It requests attribution and forbids implying NOAA endorsement. The products are U.S. Government works.
- Caveat, disclosed in the recipe: the files carry the legacy ground-segment attribute "Access is restricted to approved users only". The accepted `mpc_goes18_abi_cmi_c13_fulldisk_u16` documents the same attribute.

## Shape and conversion

The natural record is one 20-second LCFA file: its full `number_of_events`-long `event_energy` vector.

How the variable is stored on disk:
- HDF5 16-bit little-endian fixed point (signed short).
- NetCDF attribute `_Unsigned = "true"`.
- `scale_factor` 1.9023999344584512e-17 and `add_offset` 2.8514998886357517e-16 (J).
- `_FillValue` -1.
- Unfiltered 256-element chunks indexed by a version-1 B-tree.

How the recipe converts it:
- Chunks are concatenated in order and trimmed to 2n bytes.
- The stored words are written unchanged as little-endian uint16. No scale, offset or remap is applied.
- Packing attributes, datatype, chunk geometry, `event_count` and `event_id` length are checked in every file, and the run fails on any deviation.
- Platform, orbital slot, instrument, environment, dataset name and start time are checked per file.

Exclusions: every other LCFA variable (including group and flash energy), all other hours, and GOES-17/18/19.

## Accepted output

- Source files validated: 4,319 (dropped: 0; drop threshold 1,000 events)
- Primary samples: 4,319
- Primary values: 57,465,000
- Primary bytes: 114,930,000
- Sample size: minimum 2,790, median 13,453, maximum 30,591 values
- Non-fill codes: 18..65,211, mean 329.1, 27,722 distinct overall
- Fill codes (65535): 15, spread over 13 files
- Aggregate decoded sha256: `7467791b9df5193915079530f7f82e554610f9e55013d5023bdb0b292c661b32`
- Extraction ratio: about 5.4% of the downloaded bytes, because whole HDF5 files must be fetched.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself. It succeeded in 24 s with the aggregate sha256 above. Verify re-decodes through a different route: the creation-order link index, chunks placed by offset, and a struct reader.
- **Reproducibility:** `build.sh` reads only `.data/downloads`. The `h5lite.py` reader is identical to the accepted OISST copy apart from its docstring.
- **Value distribution:** I read 8 random samples and the global distribution of all 57.5M values.
  - Quantiles: p1=33, p50=162, p99=2603, p99.99=24520.
  - In joules that is about 9e-16 to 5e-14, the expected GLM fJ range.
  - The most common code is at most 1.29% of any file, and sample hashes are unique.
  - Hourly event totals follow a diurnal cycle of 0.84M to 3.5M events per hour.
  - 241 files contain codes ≥ 32768.
- **Semantic cross-check:** I summed the decoded codes per `event_parent_group_id` and compared the sums with the file's own `group_energy` variable (h5lite, its own scale and offset).
  - In 7 files the median relative error is 0.0002 to 0.004.
  - For the groups holding codes 64,731 and 65,211, only the unsigned reading reproduces `group_energy` (to 1e-5). The signed reading gives 2.5e-13 vs 3.99e-12 J, and a negative sum vs 2.43e-12 J.
  - This confirms both the variable and the `_Unsigned` uint16 labelling.
- **Rights:** I fetched the AWS registry YAML myself and confirmed that the NODD grant names the `noaa-goes16` bucket. No credentials appear in any script.
- **Novelty:** `novelty.py` finds no GLM or lightning match in `datasets/`, the registry, the ledger or downstream. All three breadth keys have 0 members. The label is `new_quantity`, not `new_modality`, because per-event energy code lists already exist in `nasa_heasarc_nicer_pi_i16`.
- **Burst files:** only 6 files have flat code distributions (more than 3,000 distinct codes). They are genuine published data.
- **Residual risk:** NOAA has turned off new GOES-16 distribution. The 2024 files are pinned by MD5 and were still downloadable on 2026-11-29, but whether they stay hosted long-term is unconfirmed.
