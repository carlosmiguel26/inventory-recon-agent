"""Unattended inventory reconciliation agent.

LOGIC_VERSION identifies the decision logic that produced a result. It is written
into every trace, so a number questioned weeks later can be tied to the exact
version of the rules that produced it. Bump it whenever checks or policy handling
change.
"""

LOGIC_VERSION = "2026.12.1"
