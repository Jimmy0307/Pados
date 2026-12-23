# SPDX-License-Identifier: AGPL-3.0-only
"""Early scheduling rule (P6). NOT WIRED: it limits nothing in the running product; its boundary tests use it.
"""
def select_provider(risk_level: str, preferred: str = "mock") -> str:
    if risk_level.lower() == "low":
        return preferred
    return "mock"

