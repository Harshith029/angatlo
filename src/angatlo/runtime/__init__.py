"""The runtime: runs the pure decision core against the outside world through ports.

`engine.Runtime` turns each WhatsApp message into a core event, calls `agent.core.step`, carries
out the commands through the ports, and saves the case. `fakes` provides a fake for every port.
"""
