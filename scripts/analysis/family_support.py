"""Shared reporting-family normalization for analysis scripts."""

from __future__ import annotations

import re


def logical_family(table_name: str) -> str:
    family = re.sub(r"_[0-9a-f]{8}$", "", table_name)
    if family.endswith("_an"):
        family = family[:-3]
    if family == "web_instit_de_credit":
        return "web_inst_de_credit"
    return family
