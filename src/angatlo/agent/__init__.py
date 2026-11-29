"""The agent: a pure decision core (`core.step`) plus the ports its adapters implement.

`step(case, event, now)` never does input or output. It returns the new case and the
commands to carry out; a runtime runs them through adapters and feeds results back as events.
"""
