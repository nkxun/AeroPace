---
name: explain-tradeoff
description: Explains commute results in plain English or Hindi, quoting assumptions, data age and uncertainty without safe or unsafe claims. Use after any plan or departure comparison, or when the user asks why.
license: MIT
---

# Explain trade-off

## Steps
1. Restate the result in plain language, in the user's language (English or Hindi).
2. Quote the engine's assumptions, data age and uncertainty.
3. Show the trade-off between time and exposure, not only the benefit.

Follow the [claims policy](references/claims-policy.md).

**Guardrail:** never estimate concentration, dose, probability or travel time yourself. Call the engine and quote what it returns. The Python engine exists, but this skill is a proposed workflow. If a result is unavailable, say so.
