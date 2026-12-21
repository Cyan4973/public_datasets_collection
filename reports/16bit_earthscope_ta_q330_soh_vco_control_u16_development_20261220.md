# EarthScope TA Q330 VCO control word (uint16): development report

## Outcome

Accepted `earthscope_ta_q330_soh_vco_control_u16`. It is one primary series, `ta_q330_soh_vco_control_counts_u16`: the raw 12-bit DAC control word of the Quanterra Q330 datalogger's GPS-disciplined crystal oscillator. The source is the state-of-health channel `VCO` (empty location, 0.1 sps), recorded at USArray Transportable Array (network TA) stations during calendar 2013.

This is the third TA Q330 SOH channel in the corpus. The other two are `earthscope_ta_q330_soh_supply_voltage_vep_u8` and `earthscope_ta_q330_sts2_mass_position_vm1_i8`. VCO is a separate miniSEED stream with a different quantity, width and dynamics: a 12-bit servo actuator word that moves in ±1 steps, with occasional PLL re-acquisition transients.

## Source and rights

- **Metadata:** NSF EarthScope fdsnws-station, `net=TA&cha=VCO&level=channel&format=text`, 2013 window. It lists 659 epochs: 648 "Quanterra 330 Linear Phase Composite", 8 "330HR" and 3 "Below 100".
- **Data:** fdsnws-dataselect, one request per station for 2013-01-01 to 2014-01-01, `loc=--`, `cha=VCO`.
- **License:** CC BY 4.0. The EarthScope data-license page says "all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)" and names SAGE as such a facility. TA (doi:10.7914/SN/TA) is a SAGE network. `download.sh` re-fetches the page and fails if that text disappears. The accepted VEP, VM1 and Hyperion TA recipes rest on the same basis.
- **Download (2026-12-20):** 88 pinned station-years, 307,048,448 bytes of miniSEED, 0 no-data and 0 invalid payloads. Including the listing and the license page, the total is 307,209,566 bytes.

## Shape and conversion

- **Selection:**
  - 212 stations have one standard-Q330 VCO epoch that spans all of 2013.
  - 176 of them pass a two-day coverage screen (2013-04-15 and 2013-10-15).
  - Every second station in code order is pinned, 88 in all.
  - About 30 south-eastern stations whose VCO archiving stops in October 2013 are excluded by the screen. This is documented.
- **Decode:**
  - The decoder is pure-stdlib Steim2/Steim1 with an X0/Xn check on every record.
  - Records are sorted by start time, overlaps are de-duplicated, and the stream is trimmed to 2013 UTC.
  - Gaps are never interpolated; the segments are joined in time order.
  - Values are stored as little-endian uint16 with no scaling. The metadata scale of 6.66667 'V' is a generic SOH placeholder and is not applied.
- **Keep rules:** applied in build and re-applied to the stored bytes in verify.
  - at least 90% complete;
  - every value in 0..4095;
  - at most 0.1% of values at the rails;
  - at least 8 distinct values;
  - no single value at 60% of the year or more;
  - movement on at least 80% of covered days.
- **Natural record:** one station's calendar-2013 VCO stream.

## Accepted output

| Measure | Value |
|---|---|
| Pinned station-years | 88 |
| Kept station-years | 86 |
| Rejected | D50A (completeness 0.881) and J52A (0.871), both incomplete |
| Primary values | 269,099,418 |
| Primary bytes | 538,198,836 |
| Median sample | 3,153,600 values |
| Completeness | 0.905–1.0 (median 1.0) |
| Value range | 1868–2626 DAC counts |
| Distinct values per sample | 34–463 |
| Dominant-value share | 1.1–15.8% |
| Zero first differences | 91.1–96.3% per sample |
| Segments | 195 in total, 1–18 per sample |
| Overlap mismatches | 0 |
| Miniseed records | 73,457, all 4096-byte Steim2 |

**Strict v2: OK.**
- The nearest family is `tr_ood:statsbomb_event_minute`, with fdist 0.362, d_bf 0.12 and c_top3 0.12.
- best_bf is 57.0 and the top operation is `zl.delta_int`.
- gap_pct is −0.15.
- There are no redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS, with no warnings.
- **verify.sh:** re-run by the judge, exit 0. All 86 samples were re-derived from the miniSEED and match byte for byte, and the manifest totals match.
- **Independent decode:** a separate struct-based Steim2 decoder written by the judge reproduces the stored bytes exactly for 121A, A04D, H48A and POKR. Each is 3,153,600 values in 851–852 records, and every record passed the Xn check.
- **Byte inspection:** all 86 samples were read.
  - Of 269,099,332 differences, 94.73% are 0, 2.64% are +1 and 2.64% are −1. Only 2,788 (0.001%) are larger.
  - The large jumps are genuine Q330 PLL re-acquisitions: the word resets to exactly 2048, the 12-bit DAC midpoint, then climbs back in a smooth damped curve (254A, D48A, F49A, G47A, M04C, Z41A). The rest are joins between gap-separated segments.
  - The value 2048 is 0.27% of all values; the longest hold at 2048 is about 30 h, at Z41A.
  - Every sha256 is distinct. No sample is degenerate.
- **Rights:** the judge read the CC BY 4.0 statement in the downloaded license page. The FDSN TA page confirms the network was operated by IRIS, with data open via the DMC. No script contains credentials, makes a network call from Python, or touches personal data.
- **Novelty:**
  - The term search found no VCO or oscillator-control family.
  - The measurement type and instrument line each match 0 families. The archive collection matches only the VEP sibling.
  - The 180 downstream le-u16 families include no VCO, oscillator or SOH family.
  - `novelty.py --url` crashes on a malformed corpus URL (a known bug), so the judge grepped the manifests by hand for `cha=VCO`; only this recipe uses it.
- **Documentation nits (not blocking):**
  - The manifest's semantic_meaning quotes the 206-station two-day probe range (1808–2557). The realized range is 1868–2626, which the README Size section and the descriptions record correctly.
  - The README does not mention the 2048-reset re-acquisition transients. They are genuine source behaviour.
