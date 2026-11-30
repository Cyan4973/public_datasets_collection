# SatNOGS Network NOAA-19 APT Weather-Satellite Downlink Frames: Ground-Station-Demodulated AVHRR Automatic Picture Transmission Images (2080-word lines, 8-bit grayscale PNG) UInt8

- Candidate id: `satnogs_noaa19_apt_avhrr_frames_u8`
- Width: uint8
- Quantity: 8-bit APT video words (AVHRR channel A visible/3B and channel B thermal-IR, plus native sync, space-view and telemetry-wedge columns), as demodulated from the 137.1 MHz APT downlink by volunteer SatNOGS ground stations
- Source: https://network.satnogs.org/
- Resources: https://network.satnogs.org/api/observations/?norad_cat_id=33591&vetted_status=good&start=2025-05-01T00:00:00Z&end=2025-05-08T00:00:00Z&format=json, https://s3.eu-central-1.wasabisys.com/satnogs-network/data_obs/2025/5/1/21/11515701/data_11515701_2025-05-01T21-54-08.png, https://network.satnogs.org/about/
- License: CC BY-SA 4.0 (SatNOGS Network observation data)
- License evidence: https://network.satnogs.org/about/
- License quote: All observations results are public and all data are distributed freely under the Creative Commons Atribution-Share Alike license. ... Observation data are freely distributed under the CC BY-SA license.
- Natural record: One SatNOGS observation (one NOAA-19 pass received by one ground station) = one decoded APT image PNG, 2080 px wide (the native APT line length: 2 x 1040 words incl. sync A/B, space view, Earth video, telemetry wedges) x ~900-2000 lines (pass length). Emit the full decoded grayscale raster per observation.
- Estimated samples: 180
- Estimated primary values: 660,000,000
- Estimated download bytes: 260,000,000
- Estimated primary bytes: 660,000,000
- Decode path: Discover observations with the SatNOGS Network REST API (norad_cat_id=33591, vetted_status=good, bounded date window such as 2025-05; paginate via the HTTP Link header, since 'page' is deprecated; ~1 request/s). Take each observation's demoddata entry ending in .png (public Wasabi S3 URL), download with curl and pin size and sha256. Decode in pure stdlib: parse PNG chunks, require IHDR width=2080, bit depth 8, colour type 0 (grayscale), non-interlaced; zlib-decompress the concatenated IDAT; undo the per-scanline filters (None/Sub/Up/Average/Paeth); write raw uint8 rows. No numpy needed.
- Novelty kind: new_source
- Measurement type: sat_radiance_raster
- Instrument line: noaa19_avhrr_apt_satnogs_groundstations
- Archive collection: network.satnogs.org/observations
- Novelty evidence: novelty.py --url https://network.satnogs.org/ --terms satnogs 'weather satellite' avhrr: no URL matches. The only term hit is the AVHRR-derived OISST i16 grid, a different product. No SatNOGS or APT recipe exists locally, in the registry, the ledger or downstream. Same measurement_type at 8 bits holds only Landsat MSS DN (statlog, MPC) and the THEMIS Mars IR mosaic. This is the first analog-radio-received meteorological-satellite imagery: Earth cloud/surface radiance plus demodulation noise, a periodic per-line sync/telemetry structure, and pass-edge static. Byte statistics should differ from scene-projected or orbital-camera rasters.
- Homogeneity: Restrict to one satellite (NOAA-19, NORAD 33591), one transmitter mode (APT at 137.1 MHz), vetted_status=good, one decoder output layout (satnogs-client APT decoder, 2080-wide 8-bit grayscale PNG), and one bounded time window (e.g. May 2025, before the August 2025 APT end-of-life). Known intra-family variation: APT channel A is AVHRR ch2 (visible) on daytime passes and ch3B at night, and SNR varies by station. Both are inherent to the native APT product. If the judge wants tighter homogeneity, the builder can keep daytime passes only, identified from the telemetry-wedge channel-ID step.
- Risks: (1) Breadth: image-like 8-bit rasters have hit zlsim WEAK before (cov_hillshade, THEMIS, SRS). APT's per-line sync/wedge structure and radio noise should help, but this is unproven. A screener zlsim probe on 1-2 PNGs would settle it. (2) Some vetted-good passes may be mostly noise. The builder could set a minimum-height floor or a cap on noise-only frames. (3) Pixel values are demodulator estimates of the transmitted 8-bit APT words (analog AM subcarrier), not the onboard digital words. The 8-bit grayscale PNG is still the archive's native artifact. (4) API politeness: paginate slowly. (5) CC BY-SA share-alike attribution must be carried in the README (FAIR-MAST CC-BY-SA precedent was accepted).
- Probe evidence: API probe for 2025-05-01..2025-05-08 (Link-header paging): 522 vetted-good NOAA-19 observations, 463 of them with an APT .png demoddata artifact, so the population is ~460 per week. One-byte range GET on a PNG returned HTTP 206. A 64-byte header read gave PNG signature, IHDR 2080 x 1800, bit depth 8, colour type 0 (grayscale). HEAD gave Content-Length 1,472,621. The license text is on network.satnogs.org/about. No payload was fetched beyond 64 header bytes.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_025901_770361.jsonl`).
