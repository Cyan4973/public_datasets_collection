# Pierre Auger Open Data SD-1500 WCD PMT trace float32 development

## Outcome

Accepted `auger_opendata_sd1500_wcd_pmt_traces_f32`. It holds the calibrated surface-detector FADC traces of real cosmic-ray air showers recorded by the Pierre Auger Observatory, taken from Open Data release 3. This is the first Auger or cosmic-ray ground-array material in the corpus. It is a new source, not a new modality: PMT waveforms already exist as `rodare_gelbe_cebr3_pmt_waveform_u16`, which are raw u16 ADC pulses from a lab scintillator. This family differs in instrument, representation (calibrated VEM decimals) and structure (multi-station event matrices with sparse shower pulses on a pedestal). Measured breadth is OK; the nearest family is downstream `gdelt_goldstein` at 0.1078.

## Source and rights

- Source: Pierre Auger Observatory Open Data portal, release 3 (2024-03-20), SD-1500 vertical selection (`evsel=1`, zenith 0-60°, 22,731 events).
- Files: `https://opendata.auger.org/releases/3/data/dataSD1500/Auger_<evid>.json`, one per event. The 1,197 selected files are pinned by Content-Length and ETag in `events.tsv`, all with Last-Modified of 18 Jan 2024. They total 449,763,710 bytes.
- Selection list SHA-256: 1779029d… for the full ID list and 9bda4f1b… for the stride list.
- License: CC BY-SA 4.0.
  - The portal disclaimer reads: "The Open Data are released under the (CC BY-SA 4.0) International License … DOI:10.5281/zenodo.10488964".
  - DataCite for 10.5281/zenodo.10488964 (version 3, 2024) gives `rightsIdentifier = cc-by-sa-4.0`.
  - `download.sh` re-checks the license sentence and the DOI on the live index page.
  - The README and manifest carry the citation, the share-alike notice and the Collaboration's non-endorsement note.
- Zenodo's 826 MB bulk zip holds the same content but returned 403 to this network, so the recipe uses paced per-event GETs.

## Shape and conversion

- Natural record: one air-shower event, i.e. one `Auger_<evid>.json`.
- Sample: every non-empty PMT trace of the event, as a little-endian float32 matrix `[n_traces, 768]`.
- Order: stations in source JSON order, then `pmt1`, `pmt2`, `pmt3`.
- Each bin is the float32 nearest to the published two-decimal value of (ADC − baseline) / VEM_peak. The source contains literal `-0.0` tokens; their sign is kept.
- Empty or dead PMTs (921) are skipped without padding and listed in `filtered/.../trace_layout.jsonl`.
- Fatal conditions: a non-empty trace whose length is not 768, any non-finite bin, or a reconstruction version other than v3r99p1-icrc-2019 or v3r99p2a-icrc-2019.
- Saturation flags, station signal, timing, start/stop bins, distance, energy and zenith stay in the sidecar only.
- Representation: `derived_operational_numeric`. This is the Collaboration's pinned, machine-facing release format; integer ADC counts are not published.
- Saturated core stations are published on the coarse low-gain lattice of about 0.5 VEM per count: 3,197 traces (12.9%) in 995 events. They are kept as part of the natural event.

## Accepted output

- Samples: 1,197 events (2004–2018)
  - Offline v3r99p1-icrc-2019: 1,129
  - Offline v3r99p2a-icrc-2019 (2018): 68
- Traces: 24,867 (921 PMTs missing)
- Primary values: 19,097,856
- Primary bytes: 76,391,424
- Values per sample: minimum 5,376, median 13,824, maximum 51,456
- Value range: −8.38 to 1041.18 VEM peak
- Per-event peak: minimum 3.36 VEM, median about 56 VEM
- Baseline (|v| ≤ 0.02): 80.9% of values
- Most frequent bit pattern per sample: median 22.6%, maximum 41.3%
- ±0 combined: 34.6% overall
- Distinct float32 values: at least 16,984 overall, about 200–320 per sample

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: re-run by the judge, `verify=ok`. It re-parses every source with Decimal tokens, checks at most two decimals, byte-compares all 1,197 samples, and checks the sidecar, index and manifest scope and the degeneracy floors.
- Independent decode: the judge's own `json.loads` → `struct.pack('<768f')` matched 3 random samples byte for byte.
- Bytes:
  - signed zeros are literal in the source;
  - no duplicate trace payloads among 24,867 traces;
  - pulses look physical: sharp rise at `signalStartBin`, then a decay over about 20 bins;
  - pedestal SD is about 0.0097 VEM.
- Version homogeneity: v3r99p2a and v3r99p1 events have matching baseline fraction, top-value fraction, pedestal SD and signal sums.
- Lattice: every coarse-lattice trace belongs to a saturated station. The README attributes the coarse lattice to "some PMTs"; the more precise cause is the published low-gain traces of saturated stations.
- Rights: the judge opened the portal disclaimer in the downloaded index page and queried the DataCite API for the release DOI. No credentials appear in any script.
- Novelty: `novelty.py` URL, terms and breadth-key queries found no Auger, air-shower or ground-array material locally, in the registry, in the ledger or downstream. The novelty kind is downgraded from the scout's `new_modality` to `new_source`, because comparable PMT waveforms exist (rodare, u16).
- Volume: the full population would be about 1.45 GB as float32, above the 1 GB cap. The uniform stride-19 subset (76 MB, 1,197 natural samples) is appropriate.
- Build: `build.sh` reads local files only and requires the per-file SHA-256s in `download_manifest.tsv` to match. Source pinning is by size and ETag, with no recipe-level SHA-256, which is consistent with accepted precedent.
