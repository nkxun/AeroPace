---
name: plan-commute
description: Compares the fastest route with a lower-exposure route for a commute, given origin, destination, mode and arrive-by time. Use when the user asks which way to go or how mode changes exposure.
license: MIT
---

# Plan commute

Use the named origin and destination or preserve the current map pins. Require a mode from the query or form. Ask for clarification if only one landmark is recognizable.

The chat handler calls the shared planner. Quote the route duration, estimated dose and uncertainty from the selected plan. Identify demo trips. For multiple routes, the engine reports how often each alternative beats the fastest in paired simulations. These rates are uncalibrated.

**Guardrail:** Use only values returned by the Python engine or provider handlers. Never invent missing readings, times, doses or probabilities.
