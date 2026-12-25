# EarthScope TA Alaska/Yukon Q330 SOH system temperature (VKI) int8 development

## Outcome

Accepted `earthscope_ta_alaska_q330_soh_system_temperature_vki_i8`. It is one native signed 8-bit primary series of Quanterra Q330 datalogger internal (system) temperature in whole degrees Celsius. The source is state-of-health channel `VKI` (0.1 sps) at USArray Transportable Array stations north of 54 N (Alaska, Yukon, northern British Columbia, Northwest Territories). One sample is one station's calendar year 2017.

This is the fifth TA Q330 SOH family, after VEP supply voltage u8, VEC supply current u8, VCO control u16 and VM1 STS-2 mass position i8. It records a different physical quantity (the thermal environment of the station hut), from a different deployment and year, and its bytes are not close to any of those siblings. Strict v2 measured STRONG: production gap −15.05%. The nearest family is `noaa_ndfd_conus_marine_wave_height_decimetre_u8` at fdist 0.202; the VM1 sibling is at fdist 0.43 in the author's pre-gate.

## Source and rights

- fdsnws-station listing (`net=TA&cha=VKI&minlatitude=54`, 2017): 202 channel epochs at 195 stations. 109 stations have exactly one standard epoch spanning 2017: `Quanterra 330 Linear Phase Composite`, scale 1.0 counts per celsius, 0.1 sps, empty location code.
- fdsnws-dataselect: one full-2017 `TA.<sta>.--.VKI` miniSEED request per pinned station. 109 of 109 payloads were valid, 431,277,056 bytes in total.
- License: CC BY 4.0. The EarthScope/GAGE facility data-license page (sha256 `43b8e6d2…ffaf90c`, 2026-12-25) says: "Effective immediately, all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)". The same page says CC BY 4.0 applies by default where no explicit license exists. DataCite metadata for doi:10.7914/SN/TA lists no rights entry, and its creator is IRIS Transportable Array, a SAGE-facility network. `download.sh` re-checks the sentence on every run. This is the same basis as the accepted TA VEP, VEC, VCO and VM1 recipes.

## Shape and conversion

- **Natural record:** one station's complete 2017 VKI stream.
- **Decode:** pure-stdlib miniSEED 2.4 and Steim1/2 decoder, the accepted VM1/VEP code. Every record must be stream `TA.<sta>.--.VKI` with blockette 1000 encoding 10 or 11, word order 1 and a rate within 1e-4 of 0.1 sps, and must pass the X0/Xn check. All realized records were Steim2, in 512- and 4096-byte record lengths.
- **Assembly:** records are sorted by start time and overlaps de-duplicated (0 mismatching overlap values). Gaps are concatenated without filling and recorded per sample: 3,287 segments and 3,184 gaps in total. The stream is trimmed to [2017-01-01, 2018-01-01).
- **Storage:** integer counts (°C) stored as two's-complement int8 with no scaling. Any value outside −128..127 is fatal; none occurred.
- **Keep rule:**
  - at least 90% of 3,153,600 values;
  - at least 20 distinct values;
  - no value covering 50% or more of the year;
  - no value held for 30 days or more (259,200 consecutive stored values).
- **Rejected:**
  - incomplete: H25L 0.434, P17K 0.891, P29M 0.748, S14K 0.500, U35K 0.468;
  - flat run: POKR, which held 3–5 °C for runs of up to 94 days.
- **Why 30 days:** the threshold was chosen from the observed data. It separates POKR (94 days) from R32K, which was kept: a 26.5-day late-winter plateau at 7 °C inside a −10..32 °C annual cycle. Every other kept station's longest run is at most 4 days.

## Accepted output

- Pinned station-years: 109
- Primary samples: 103 (29 of them 100% complete)
- Primary values: 322,418,839
- Primary bytes: 322,418,839 (int8, one series `ta_alaska_q330_system_temperature_vki_celsius_i8`)
- Minimum sample: 2,843,880 values
- Median sample: 3,153,468 values
- Maximum sample: 3,153,600 values
- Value range: −38..48 °C
- Per sample: 27–87 distinct values, mode share 0.027–0.156, zero-difference fraction 0.889–0.985
- Latitudes: 55.33–71.99 N
- Aggregate SHA-256 of samples concatenated in sample-path order: `b72914de0b624170eebd872c6ca8bfa4f1aba0da4ac82727fed2aa970e83e017`
- Strict v2: STRONG, best_bf 101.86, top op `zl.range_pack`, gap_pct −15.05%, nearest fdist 0.2019. No redundant series, no sibling clones, no fill warnings, no interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it myself; exit 0 in 2 min 16 s. It ran the selftest, re-decoded all 109 sources, compared all stored bytes, re-applied the policy to the signed read-back, checked index fields and checked manifest totals (103 / 322,418,839).
- **Independent decode:** a separate stdlib Steim2 decoder I wrote under /tmp, sharing no code with the recipe, reproduced the stored bytes exactly for A36M, V35K, R32K and E23K (E23K has 1,030 segments and mixed record lengths).
- **Byte inspection:**
  - 4-week min/mean/max blocks show coherent annual cycles; for example M22K runs −31..42 and coastal V35K 2..30.
  - Steps between samples are almost all ±1 °C. Larger jumps occur only at gap joins.
  - No sentinels. All sample hashes are distinct.
  - The int8 width is native: whole degrees within −38..48.
- **Scripts:** `build.sh` and `verify.sh` are local-only. There are no credentials in any script.
- **Rights:** license page text checked in the downloaded copy, and DataCite rights metadata probed.
- **Novelty:**
  - Term search (VKI, system temperature, datalogger_internal, internal temperature, Q330), plus `--type`, `--instrument` and `--archive`: no VKI or datalogger-temperature recipe locally, in staging, the registry, the ledger or downstream.
  - `novelty.py --url` crashed on a malformed URL elsewhere in the corpus (a tooling issue), so I grepped the manifests for VKI instead: only this staging recipe matches.
  - Labelled `new_content_same_modality`. The quantity is new within the TA source, but 8-bit whole-degree temperature series already exist (ASOS i8, IPMI processor temperature u8, battery cell temperature i8).
