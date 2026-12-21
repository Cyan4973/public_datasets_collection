# PMData Sports Logging Dataset (Simula, OSF vx4bk, CC BY 4.0): Fitbit Versa 2 Wrist-Tracker Per-Minute Step Counts (fitbit/steps.json, native integer steps per minute, observed 0-182) over About 5 Months of Free Living, One Participant per Sample (16 participants), UInt8

- Candidate id: `osf_pmdata_fitbit_versa2_minute_steps_u8`
- Width: uint8
- Quantity: Device-computed step count per minute from a wrist-worn Fitbit Versa 2. Zero-inflated (50-77% zeros) and bursty, with walking bouts at about 90-120 and running near 150-180 steps/min.
- Source: https://osf.io/vx4bk/
- Resources: https://osf.io/download/gjpz5/, https://osf.io/download/7gw4j/, https://osf.io/download/rsze5/, https://api.osf.io/v2/nodes/vx4bk/files/osfstorage/5e99d05ef135350590d5316d/
- License: CC-BY-4.0
- License evidence: https://api.osf.io/v2/nodes/vx4bk/
- License quote: OSF node vx4bk ('PMData: A Sports Logging Dataset', public) has license 'CC-By Attribution 4.0 International' (api.osf.io/v2/licenses/563c1cf88c5e4a3877f9e96a). The landing page datasets.simula.no/pmdata says: 'PMData is licensed under a Creative Commons Attribution 4.0 International (CC BY 4.0) License, which permits use, sharing, adaptation, distribution and reproduction in any medium or format'.
- Natural record: One participant's complete fitbit/steps.json export: a JSON list of {dateTime, value} minute records over the roughly 5-month logging period (Nov 2019 to Mar 2020), 2.5-11.2 MB each.
- Estimated samples: 16
- Estimated primary values: 1,530,000
- Estimated download bytes: 78,800,000
- Estimated primary bytes: 1,530,000
- Decode path: Discover the 16 per-participant steps.json files through the OSF API (folder pmdata/pNN/fitbit; sizes and sha256 are in the file metadata) and curl them with -L (they redirect to OSF storage, range-capable). Parse with the stdlib json, take int(value) in file order, check 0 <= v <= 255 (observed max 182) and write bytes(). The timestamps are auxiliary only.
- Novelty kind: new_quantity
- Measurement type: wearable_step_count
- Instrument line: Fitbit Versa 2 wrist activity tracker (Fitbit API intraday steps)
- Archive collection: OSF PMData (Simula Research Laboratory, osf.io/vx4bk)
- Novelty evidence: There is no step-count measurement_type in novelty.py --vocabulary. The only step-count entry is physionet_nhanes_minute_actisteps_u8, screened out for NCHS DUA rights, not for novelty. PMData has no NCHS chain: it is the participants' own Fitbit exports, published by Simula under CC BY 4.0. novelty.py --url osf.io/vx4bk matches the host only (goldencheetah, a different source). --type step_count / --archive osf: 0 matches. Terms pmdata and 'steps per minute': no ledger, registry or downstream hits. The Fitbit HR family (zenodo_mturk_fitbit_heartrate_u8) is a different quantity from a different study. Strict v2 feature probe (read-only, 7 participant prefixes): nearest fdist was 0.395 (gcc_raw_stick_x_i8), then 0.422 (MID-360 reflectivity). Lotek collar activity counts were at 0.53.
- Homogeneity: One device model (Fitbit Versa 2), one export field, one unit (steps/min) for all participants. Emit as published, one sample per participant, with no gap filling or resampling.
- Risks: 1) Only 16 samples: this is the whole source population, acceptable under the 'limited source' guidance. Primary output is small (about 1.5 MB) but well above the floor (median about 90k values). 2) For participants other than p01 the export skips some minutes (about 13% of steps are 2-4 min apart). The builder must keep record order and must not invent zeros. 3) datasets.simula.no has a broken TLS chain (curl error 60), so use the OSF links only; OSF responded normally (206 range responses). 4) Personal-data check: anonymised participant IDs only, collected with consent for publication. The recipe should emit step counts only and leave out food images, Google Docs and exercise data.
- Probe evidence: OSF API node vx4bk is public and CC BY 4.0. The pmdata folder has p01-p16, each with fitbit/steps.json. Sizes in bytes: 11203988, 5520756, 2720044, 4443147, 5711633, 6058609, 5557049, 5168033, 4369720, 3878359, 4778957, 4299815, 2499782, 3534888, 5049018, 4015489, total about 78.8 MB. The OSF metadata gives sha256 hashes. Range GET 0-300000 on osf.io/download/gjpz5 returned 206 with Content-Range bytes 0-300000/11203988. Prefixes of 7 participants (5.8k-7.8k minutes each) were all integers: zero share 0.50-0.77, max 125-182, H0 about 2.25, xz about 0.27 B/value.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_045546_931308.jsonl`).
