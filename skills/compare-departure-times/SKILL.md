---
name: compare-departure-times
description: Compares departure times for a commute and suggests a leave-by window with the time versus exposure trade-off. Use when the user asks when to leave or must arrive by a given time.
license: MIT
---

# Compare departure times

Use a precise IST departure, relative offset or arrival deadline. Preserve other form selections. Ask for clarification for vague times or departures outside the supported horizon.

Use the planner's departure windows and report the suggested departure, arrival, extra wait and estimated dose. If no slot meets the deadline, say so.

**Guardrail:** Use only values returned by the Python engine or provider handlers. Never invent missing readings, times, doses or probabilities.
