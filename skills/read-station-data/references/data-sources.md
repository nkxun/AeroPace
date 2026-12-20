# Data sources

- Station readings: the current client targets [retired OpenAQ v2 endpoints](https://docs.openaq.org/errors/gone). Treat bundled Lucknow station values as demo data. Do not report them as observations or use them to validate forecasts.
- Forecast shape: Open-Meteo air-quality API (CAMS global model). Good for when, not where inside a city. Attribute CAMS and Open-Meteo.
- Road network: OpenStreetMap (informal roads may be missing).
- AQI is not concentration: prefer raw PM2.5, and check which AQI breakpoints a feed uses before converting.
