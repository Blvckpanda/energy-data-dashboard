# Power-Curve Cross-Check (updated 2026-11-28)

Arithmetic parity validation of the pipeline's binned wind power curve
(`analyse._compute_power_curve`), originally run on 2026-11-05 and
re-verified after aligning the bins to IEC 61400-12-1:2022 centres.
Reproduce it from the repository root with:

```
.venv/Scripts/python.exe scripts/crosscheck_power_curve.py
```

## Method

- Data: the real wind SCADA run, `data/turbine.csv`, loaded and cleaned
  through the pipeline itself (`ingest` + `clean`).
- Frame: 39,267 of 50,530 rows (77.7%) survive the pipeline's own
  operational-row exclusion rule (reference and primary power above the
  registry's minimum thresholds); every implementation sees identical
  rows.
- Implementations compared:
  1. The pipeline curve (pandas `pd.cut(..., right=False)` on centred
     IEC bins `[v - 0.25, v + 0.25)`).
  2. A vendored equivalent of OpenOA's `openoa.utils.power_curve.functions.IEC`
     binned-mean algorithm (`windspeed_start=-0.25`, `bin_width=0.5`,
     BSD-3; re-implemented with numpy floor arithmetic, no OpenOA install
     required).
  3. A pandas `pd.cut` reference written independently of (1) and (2).
- Conventions fixed before comparing: identical IEC 61400-12-1:2022
  left-closed/right-open 0.5 m/s bins centred on integer multiples of
  0.5 m/s (`3.0, 3.5, 4.0, … m/s`), common wind-speed range 0 to 25 m/s,
  and only bins with at least 6 valid samples in the cross-check frame
  (a stricter bar than the registry's 3-sample sufficiency minimum).
- brightwind was rejected for this check: it is a wind
  resource-assessment library, and its power-curve API is not a fit.

## Results

All 43 comparable bins (0.5 m/s bins centred at 3.0 to 24.0 m/s):

| Bin (m/s) | Centre (m/s) | Samples | Pipeline (kW) | OpenOA (kW) | Reference (kW) | OpenOA diff | Reference diff |
|---|---|---|---|---|---|---|---|
| [2.75, 3.25) | 3.0 | 374 | 20.78 | 20.78 | 20.78 | 0.000% | 0.000% |
| [3.25, 3.75) | 3.5 | 1,152 | 44.13 | 44.13 | 44.13 | 0.000% | 0.000% |
| [3.75, 4.25) | 4.0 | 1,735 | 98.39 | 98.39 | 98.39 | 0.000% | 0.000% |
| [4.25, 4.75) | 4.5 | 1,793 | 184.06 | 184.06 | 184.06 | 0.000% | 0.000% |
| [4.75, 5.25) | 5.0 | 1,725 | 285.47 | 285.47 | 285.47 | 0.000% | 0.000% |
| [5.25, 5.75) | 5.5 | 2,012 | 402.30 | 402.30 | 402.30 | 0.000% | 0.000% |
| [5.75, 6.25) | 6.0 | 2,216 | 546.76 | 546.76 | 546.76 | 0.000% | 0.000% |
| [6.25, 6.75) | 6.5 | 2,274 | 713.07 | 713.07 | 713.07 | 0.000% | 0.000% |
| [6.75, 7.25) | 7.0 | 2,320 | 902.86 | 902.86 | 902.86 | 0.000% | 0.000% |
| [7.25, 7.75) | 7.5 | 2,254 | 1,122.43 | 1,122.43 | 1,122.43 | 0.000% | 0.000% |
| [7.75, 8.25) | 8.0 | 2,141 | 1,364.42 | 1,364.42 | 1,364.42 | 0.000% | 0.000% |
| [8.25, 8.75) | 8.5 | 1,927 | 1,606.60 | 1,606.60 | 1,606.60 | 0.000% | 0.000% |
| [8.75, 9.25) | 9.0 | 1,723 | 1,864.23 | 1,864.23 | 1,864.23 | 0.000% | 0.000% |
| [9.25, 9.75) | 9.5 | 1,596 | 2,114.78 | 2,114.78 | 2,114.78 | 0.000% | 0.000% |
| [9.75, 10.25) | 10.0 | 1,539 | 2,353.17 | 2,353.17 | 2,353.17 | 0.000% | 0.000% |
| [10.25, 10.75) | 10.5 | 1,553 | 2,612.44 | 2,612.44 | 2,612.44 | 0.000% | 0.000% |
| [10.75, 11.25) | 11.0 | 1,406 | 2,840.78 | 2,840.78 | 2,840.78 | 0.000% | 0.000% |
| [11.25, 11.75) | 11.5 | 1,351 | 3,078.50 | 3,078.50 | 3,078.50 | 0.000% | 0.000% |
| [11.75, 12.25) | 12.0 | 1,218 | 3,278.95 | 3,278.95 | 3,278.95 | 0.000% | 0.000% |
| [12.25, 12.75) | 12.5 | 1,131 | 3,420.39 | 3,420.39 | 3,420.39 | 0.000% | 0.000% |
| [12.75, 13.25) | 13.0 | 956 | 3,490.28 | 3,490.28 | 3,490.28 | 0.000% | 0.000% |
| [13.25, 13.75) | 13.5 | 778 | 3,509.56 | 3,509.56 | 3,509.56 | 0.000% | 0.000% |
| [13.75, 14.25) | 14.0 | 591 | 3,503.67 | 3,503.67 | 3,503.67 | 0.000% | 0.000% |
| [14.25, 14.75) | 14.5 | 517 | 3,462.59 | 3,462.59 | 3,462.59 | 0.000% | 0.000% |
| [14.75, 15.25) | 15.0 | 454 | 3,492.30 | 3,492.30 | 3,492.30 | 0.000% | 0.000% |
| [15.25, 15.75) | 15.5 | 374 | 3,490.80 | 3,490.80 | 3,490.80 | 0.000% | 0.000% |
| [15.75, 16.25) | 16.0 | 354 | 3,521.43 | 3,521.43 | 3,521.43 | 0.000% | 0.000% |
| [16.25, 16.75) | 16.5 | 274 | 3,499.69 | 3,499.69 | 3,499.69 | 0.000% | 0.000% |
| [16.75, 17.25) | 17.0 | 228 | 3,527.35 | 3,527.35 | 3,527.35 | 0.000% | 0.000% |
| [17.25, 17.75) | 17.5 | 221 | 3,552.88 | 3,552.88 | 3,552.88 | 0.000% | 0.000% |
| [17.75, 18.25) | 18.0 | 211 | 3,546.07 | 3,546.07 | 3,546.07 | 0.000% | 0.000% |
| [18.25, 18.75) | 18.5 | 203 | 3,553.93 | 3,553.93 | 3,553.93 | 0.000% | 0.000% |
| [18.75, 19.25) | 19.0 | 170 | 3,548.72 | 3,548.72 | 3,548.72 | 0.000% | 0.000% |
| [19.25, 19.75) | 19.5 | 166 | 3,559.57 | 3,559.57 | 3,559.57 | 0.000% | 0.000% |
| [19.75, 20.25) | 20.0 | 106 | 3,570.06 | 3,570.06 | 3,570.06 | 0.000% | 0.000% |
| [20.25, 20.75) | 20.5 | 87 | 3,564.04 | 3,564.04 | 3,564.04 | 0.000% | 0.000% |
| [20.75, 21.25) | 21.0 | 47 | 3,560.27 | 3,560.27 | 3,560.27 | 0.000% | 0.000% |
| [21.25, 21.75) | 21.5 | 20 | 3,559.48 | 3,559.48 | 3,559.48 | 0.000% | 0.000% |
| [21.75, 22.25) | 22.0 | 22 | 3,569.72 | 3,569.72 | 3,569.72 | 0.000% | 0.000% |
| [22.25, 22.75) | 22.5 | 8 | 3,599.61 | 3,599.61 | 3,599.61 | 0.000% | 0.000% |
| [22.75, 23.25) | 23.0 | 19 | 3,601.44 | 3,601.44 | 3,601.44 | 0.000% | 0.000% |
| [23.25, 23.75) | 23.5 | 9 | 3,601.37 | 3,601.37 | 3,601.37 | 0.000% | 0.000% |
| [23.75, 24.25) | 24.0 | 10 | 3,601.32 | 3,601.32 | 3,601.32 | 0.000% | 0.000% |

Overall mean absolute difference vs the pipeline: OpenOA 0.000%,
reference 0.000%. No bin disagrees by more than 2%.

## What This Cross-Check Proves — and Does Not Prove

This check verifies **binning arithmetic parity**: given the same
pre-filtered operational frame and identical IEC-centred `[v - 0.25, v + 0.25)`
intervals, `analyse._compute_power_curve`, a numpy floor implementation
mirroring OpenOA's `IEC(windspeed_start=-0.25)`, and an independent pandas
reference compute the exact same bin means (0.000% mean absolute difference
across all 43 bins).

It does **not** make a SCADA dataset equivalent to a full IEC 61400-12-1
performance test campaign. Known SCADA deviations remain and are disclosed
in the report: nacelle anemometer wind speeds (not a calibrated met mast),
no air-density normalisation, 10-minute pre-aggregated rows, and operational
filtering that excludes zero-output periods (which can include curtailment
or downtime — 1,788 rows above 4 m/s in this dataset).
