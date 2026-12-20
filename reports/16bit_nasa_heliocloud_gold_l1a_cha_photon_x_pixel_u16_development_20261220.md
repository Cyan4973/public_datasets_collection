# GOLD L1A Channel-A photon X-pixel uint16 development

## Outcome

Accepted `nasa_heliocloud_gold_l1a_cha_photon_x_pixel_u16`. It is the first GOLD (Global-scale Observations of the Limb and Disk) family in the corpus: the per-photon detector X address of the far-ultraviolet imaging spectrograph's Channel A, emitted as native uint16.

X is the dispersion (wavelength) axis of a 12-bit delay-line MCP photon-counting detector. Each sample is one complete L1A one-minute photon list from a dayside Earth-disk scan, kept in photon arrival order.

At 16 bits, the closest existing material is:
- NICER PI energy channels (`nasa_heasarc_nicer_pi_i16`)
- event-camera pixel addresses (`tumvie_prophesee_gen4_events_xy_u16`)

Neither is a spectrograph photon list. Strict v2 measured OK.

## Source and rights

- **Source:** the NASA GSFC HelioCloud bucket `gov-nasa-hdrl-data1`. It is anonymous HTTPS and not requester-pays, and mirrors CDAWeb `spdf/cdaweb/data/gold/level1a/YYYY/DDD/`.
- **Pins:** 120 keys in `sources.tsv`, sha256 `285fa70075014e8871ecccd90f8bcba41a2a7fa95b8750c2667c23ec7a8ed991`.
  - 118 are `v02_r01` and 2 are `v02_r03`, the highest revision of each minute.
  - Each key has a pinned size and MD5, and the MD5 equals the ETag of the single-part object.
  - Download total: 762,344,025 bytes, with files from 2.13 to 18.9 MB.
- **License:** CC0-1.0.
  - The NASA Science Data Licenses page says: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero." The evidence copy has sha256 `9d9fd859…`.
  - The SPASE record for GOLD L1C (published by SPDF) declares CC0-1.0, "applicable to all publicly available NASA Heliophysics data products."
  - In-file globals: Project `NASA > GOLD`, NASA contract NNG12PQ28C, `Rules_of_Use = 'Public Data for Scientific Use'`. This is the same ISTP label as the accepted ICON IVM-A recipe, and it is not a restrictive notice.

## Shape and conversion

- **Selection:**
  - 120 target days are evenly spaced from 2021-03-01 to 2026-05-31.
    - Channel A was off or empty from 2018-10 to early 2021.
    - The archive ends at 2026 DOY 153.
  - On each day, the recipe takes the middle minute of a rotating ≥8-minute run of files larger than 2 MB that starts between 10:00 and 18:59 UT.
- **Regime test:** a minute is kept only if every packet has `Obs_Type == 1` and `Slit_Position == 6`, and `Channel_ID == 0`. Build and verify apply this test independently.
  - Seven pinned minutes failed and were excluded: Obs_Type 3, 0, 0, 0/3/12, 0, 2, and 0/2. They are logged in `filtered/<id>/build_report.json`.
- **Decode:** `h5lite.py` is the pure-stdlib walker, byte-identical to the accepted GLM recipe's copy. Each 15,358-photon chunk is inflated and then unshuffled across 2 byte lanes; the padding of the last chunk is dropped.
  - Decoded length = dataspace = `sum(Total_Packet_Events)`.
  - No `_FillValue` 65535 occurs, and max ≤ 4095.
- **Excluded fields:** Y (the symmetric spatial sibling axis), pulse height, time, and Channel B. None are emitted.
- **Native traits kept as-is:**
  - The X=0 overflow address, mostly paired with Y=4095 and low pulse height, makes up 0.26–32.1% of photons per minute (mean 8.5%). There is no per-photon validity flag in L1A.
  - Each packet opens with one fixed fiducial event at X≈240.

## Accepted output

- Pinned minutes: 120. Samples: 113 (2021: 18, 2022: 22, 2023: 22, 2024: 22, 2025: 20, 2026: 9)
- Primary values: 193,144,184; primary bytes: 386,288,368 (uint16 LE)
- Sample size: minimum 761,147, median 1,644,705, maximum 5,336,158 values
- Distinct addresses per sample: 1,669–2,655
- Aggregate SHA-256 of the samples, in path order: `b9861258ea6e5e6d6819293c1a4df1fcfdb8d07d83469cd84e4d1643117865ec`
- Strict v2: OK.
  - Nearest family: `azure_llm2024_inference_generated_tokens_u16`, fdist 0.313, d_bf 0.26, c_top3 0.28.
  - best_bf 1.78, top operation `zl.entropy`, production gap −0.03%, mode share 0.23.
  - No redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate and verify:** `gate.py` passed with no warnings. My own run of `verify.sh` gave verify_ok in 74 s; the independent decoder byte-compares all 113 samples.
- **Bytes:** I decoded samples from 2021 to 2026 with `struct`, and decoded Event_X and Event_Y from two raw files.
  - X has a line spectrum between about 1000 and 2600, while Y has a smooth spatial profile, which confirms the axis claim.
  - The X=0 events pair with Y=4095.
  - The fiducial at the start of each packet is X≈240, Y≈3194, P≈128, about 0.04% of photons.
  - X=4095 is at most 1.1% of any sample, and all 113 sample hashes are distinct.
- **Homogeneity:** I scanned `GYM_Position` across all 113 files. The spectral peak moves only when the grating yaw mechanism changes (275, 294, 313, 247, 213, 201, 198, 230, 263, 283, 200, 238).
  - Within one GYM setting, the dominant peak alternates between about 1075 and 1327. The spacing of about 5 nm fits OI 130.4 versus OI 135.6 nm.
  - This is the same lattice and generation process, so I judged it homogeneous.
- **Rights:** I re-read the license evidence and its sha256 matches the pin. I fetched the SPASE GOLD L1C record myself (CC0-1.0, Open), and dumped the in-file global and Event_X attributes.
- **Novelty:** `novelty.py --url` crashes on a malformed URL in another recipe, so I ran it through a /tmp shim that tolerates bad URLs. No GOLD match exists in datasets, staging, the registry, the ledger or downstream.
  - `--type photon_event_attributes` lists only NICER PI at 16 bits.
  - I labelled the family `new_source`, not `new_modality`, because photon-event lists already exist at 8, 16 and 32 bits.
- **Safety:** no credentials appear in any script, and build and verify make no network calls.
- **Documentation nits (not blocking; worth fixing when the recipe is next touched):**
  - The manifest's resource note says files are "3.0-8.0 MB each", but the pins are 2.13–18.9 MB.
  - The README says "roughly 1,700-2,300 distinct addresses", but the realized range is 1,669–2,655.
  - The semantic text names OI 135.6 as the peak, but the dominant peak is often the short-wavelength-edge line near X≈1075, and the spectrum shifts with `GYM_Position`.
  - A comment in verify.py still says the X=0 pile is 1–15%, but the realized range is 0.26–32%.
