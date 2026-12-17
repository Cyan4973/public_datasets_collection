# EarthScope 4P MT-TA NIMS telluric E-field (LQN) int32 development

## Outcome

The recipe `earthscope_4p_mt_telluric_efield_lqn_counts_i32` is accepted after one repair cycle.

It collects the north-south telluric (geoelectric) field channel `LQN` of the NSF EarthScope USArray Magnetotelluric Transportable Array (FDSN network 4P). The values are native NIMS digitizer counts across buried 100 m Pb-PbCl2 electrode dipoles.

This family is distinct from the accepted `earthscope_4p_mt_magnetic_field_counts_i32`:
- The magnetic recipe holds fluxgate B-field channels LF* at 100.9048 counts/nT. It explicitly excludes LQN and LQE.
- This recipe holds the electric field, a different physical quantity, from different channel objects.

The first submission put two digitizer gain regimes into one series. The repair splits them into two lattice-homogeneous primary series.

## Source and rights

- Source: NSF EarthScope FDSN web services.
  - `fdsnws-station` channel listing for `net=4P&cha=LQN`: 1,854 epochs, a live listing.
  - `fdsnws-dataselect` miniSEED, requested in 4-day windows.
- Downloaded: 303 windows, 240,951,296 bytes of 4096-byte miniSEED 2.4 Steim2 records. There were no 204/404 windows. The decoded value count and the sha256 of the concatenated payload are pinned per epoch in `selection.tsv`.
- License: CC BY 4.0. The DataCite rightsList for DOI 10.7914/SN/4P_2006 is `cc-by-4.0`, SPDX, with the legalcode URI. The title is "NSF EarthScope MT-TA", the publisher is IRIS, and the creators are Schultz, Pellerin, Egbert, Woodward and Frassetto. The grant is network-wide.
- Citation: Schultz, A., et al. (2006), NSF EarthScope MT-TA, https://doi.org/10.7914/SN/4P_2006.

## Shape and conversion

**Selection.** 52 LQN channel epochs at 52 distinct sites, four per calendar year 2006-2018.
- They are chosen by a longitude-binned, closest-to-21-day rule among the standard epochs: empty location, `100.0 meters`, `40960.0` mV/km, 1.0 sps, and 14-42 days long.
- Three epochs that returned 404 in coverage probes were replaced. They are listed in `excluded_epochs.tsv`.

**Natural record.** One station deployment epoch, split only at real data gaps. Each sample is one contiguous 1 sps segment.

**Decode.**
- A pure-stdlib Steim2 decoder checks every record for X0/Xn, length 4096, encoding 11, word order 1, exact stream and rate factor 1/1.
- Records are sorted and window-boundary repeats removed: 250 one-sample overlaps were trimmed, none of them differing.
- Two leap-second continuations are kept as continuous sampling.
- Segments under 1,000 values are dropped: 11 fragments, 782 values.
- The flatline rule dropped nothing.

**Gain-regime routing.** This is the repair.
- Every kept segment is entirely on one lattice:
  - gcd 1, with values limited to ±2^23;
  - or gcd 10, with values limited to ±10·2^23.
- Each segment is routed by gcd. Any other gcd, or a range violation, fails the build.
- Values are stored exactly as archived; step10 is not divided by 10.
- MTE15 2008, WIH38 2012 and MID41 2012 switch regime only at gaps and contribute to both series.

## Accepted output

| series | samples | values | bytes | stations | years | max \|v\| |
|---|---|---|---|---|---|---|
| `mt_nims_efield_north_lqn_100m_step1_counts_i32` | 48 | 42,571,797 | 170,287,188 | 24 | 2006-2013 | 8,388,606 |
| `mt_nims_efield_north_lqn_100m_step10_counts_i32` | 86 | 51,248,972 | 204,995,888 | 31 | 2008, 2010-2018 | 83,885,970 |

- Total: 134 samples, 93,820,769 values, 375,283,076 bytes.
- Segment sizes: 1,036 to 1,886,343 values, median 777,254.
- Gaps: 93.
- Coverage: at least 94.7% of nominal per epoch.

**Strict v2 (driver):** verdict OK.

| series | best_bf | top op | gap | nearest | fdist | d_bf | c_top3 | nearest's gap |
|---|---|---|---|---|---|---|---|---|
| step1 | 2.293 | delta_int | -4.66 % | local TA hyperion infrasound | 0.175 | 0.015 | 0.066 | 0.03 % |
| step10 | 2.836 | range_pack | -3.51 % | seismic_waveform_i32 | 0.354 | 0.010 | 0.086 | — |

- For step1, two clone criteria fail: fdist is above 0.15, and the gap difference is 4.69 pp with the candidate off parity.
- There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **verify.sh.** I ran it myself: exit 0 in 89 s.
  - selftest ok, including the lattice/range cases;
  - 52 epochs, 134 samples and 375,283,076 bytes re-decoded and byte-compared;
  - 24 and 31 stations per series;
  - manifest totals matched per series.
- **build.sh.** It uses local `.data/downloads` only. The decoder holds no network code and no credentials.
- **Byte profile.** I profiled all 134 stored files independently with stdlib `array('i')`.
  - The gcd per file is exactly 1 for step1 and 10 for step10, matching the index `value_gcd`.
  - Series peaks are 8,388,606 and 83,885,970. Twenty-six of the 31 step10 stations exceed 2^23.
  - Values cross zero, and 30-100% per segment lie beyond int16.
  - Zero-diff fraction is below 0.5%, the longest flat run is 3 samples or fewer, and near-rail occupancy is ≤2e-5.
  - Rail-to-rail jumps (5,729 in step1, 1,207 in step10) come in bursts during noisy hours. They are genuine archived instrument output, kept unclipped as documented.
- **Ingest stats.** 0 differing overlaps, 0 unaligned overlaps, 0 degenerate segments.
- **Rights.** I fetched the DataCite record for 10.7914/SN/4P_2006 myself: CC BY 4.0.
- **Novelty.**
  - `novelty.py --terms` matches only the magnetic sibling.
  - `--type/--instrument/--archive` return 0, 0 and 0 matches.
  - Downstream has only the `mt_nims_bfield_*` families.
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus. That is a tooling bug, so I grepped the manifests instead.
  - The magnetic sibling is not among the ten nearest Strict v2 neighbours of either series.
