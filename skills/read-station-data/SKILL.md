---
name: read-station-data
description: Reads recent air-quality station readings and the short-term forecast shape for a city, with data age and gaps. Use when the user asks what the air is like now or which stations are reporting, or before planning a trip.
license: MIT
---

# Read station data

Use the station handler for observations near Lucknow. Identify the provider, age and units in the map popup. Show only matched model comparisons. Label demo stations clearly.

See [data sources](references/data-sources.md).

**Guardrail:** Use only values returned by the Python engine or provider handlers. Never invent missing readings, times, doses or probabilities.
