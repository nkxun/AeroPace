# Data sources

- Station readings: optional [OpenAQ v3](https://docs.openaq.org/resources/latest) observations. Quote the actual provider, time and age. Exclude demo markers and unmatched hours from comparisons. The descriptive comparison is not a held-out evaluation.
- Forecast shape: Open-Meteo air-quality API (CAMS global model). Good for when, not where inside a city. Attribute CAMS and Open-Meteo.
- Road network: OpenStreetMap (informal roads may be missing).
- AQI is not concentration: prefer raw PM2.5, and check which AQI breakpoints a feed uses before converting.
