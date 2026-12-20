# Station evaluation

**Evidence so far.** A single Lucknow connectivity check returned six recent observations with both same-hour and future model values. No observations were retained from that check. There is no measured forecast accuracy, interval coverage or personal exposure accuracy to report yet. The tests use artificial values to check the arithmetic.

## Collect a prospective series

1. Configure the OpenAQ key as described in the [README](../README.md). Inspect the live response at `/api/stations` for the providers and numeric `location_id` values. Only the first 100 locations in the discovery query are searched.
2. Check each provider's data licence and the applicable [OpenAQ terms](https://openaq.org/terms-of-use/) and [Open-Meteo terms](https://open-meteo.com/en/terms). Collect and retain only permitted data. Credit the original station network via OpenAQ and CAMS via Open-Meteo. The repository licence covers code. It grants no additional rights to provider data.
3. Choose a fixed panel of up to ten eligible monitors before analysis. From the repository root, replace the example IDs below with approved IDs. Run capture once per hour at a consistent minute. Use the same directory and panel throughout a study. The app never schedules collection.

```sh
python -m tools.evaluate capture --stations 123 456
python -m tools.evaluate report
```

Each successful capture writes one JSON file per IST hour under ignored `data/evaluation/`. Files include requested IDs, source, capture time, monitor identity, coordinates, observation time, PM2.5 and model values. Protect that folder and remove expired data according to your retention permissions. The collector refuses a second capture in the same hour. A provider outage records missing observations. Demo readings never enter the analysis.

## Read the report

- **Availability** counts missing observations divided by requested station slots in recorded captures. Entirely skipped runs are outside this denominator. A reading up to three hours old can be present in several captures. The analysis keeps the first available reading per station and IST hour. Inspect the missing forecast, pending and unmatched counts alongside scores.
- **Same-hour comparison** evaluates the model at each station against the median of all *other* reporting panel stations in the same hour. Both scores use identical observed targets. This is a leave-one-station-out baseline. The regional model may incorporate monitoring data upstream. Neither spatial independence nor out-of-sample model training is guaranteed.
- **Prospective comparison** freezes the model value for the start of the second following clock hour. A capture at 12:15 IST predicts the 14:00 bucket. The persistence baseline uses the most recent reading already available at 12:15. Both are scored against the same later observation. A same-hour model lookup cannot substitute for a missing forecast. Pending targets lie beyond the last capture hour. Delayed observations may still resolve unmatched targets.
- **Errors** are in µg/m³. MAE is mean absolute error. RMSE is the square root of mean squared error. Each matched station-hour has equal weight. Compare within each pair and report its sample size. Empty comparisons return null. Keep missing and unsuccessful runs in the study record.
- **Station interval** targets 80% coverage. For each monitor use the most recent 100 absolute forecast errors available by prediction time, requiring at least 20. The radius is the sorted error at one-based rank ceil(0.8 × (n + 1)). Coverage is the fraction of eligible observations within that radius of their prediction. The 80% figure is a target. Temporal dependence and drift can change actual coverage.

The dashboard's simulated trip P10–P90 range is a separate quantity in µg. Calibrating that range requires independent trip measurements and ventilation information. Station data alone cannot validate inhaled dose, route-level gradients or health benefits.
