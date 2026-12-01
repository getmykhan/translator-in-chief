"""Churn scoring with the trained weights."""
import json
from pathlib import Path

import torch
from features import normalize

_weights = json.loads((Path(__file__).parent / "weights.json").read_text())
_w = torch.tensor(_weights["w"], dtype=torch.float64)
_b = torch.tensor(_weights["b"], dtype=torch.float64)


def score(tenure_months: int, monthly_cents: int, tickets: int) -> float:
    x = torch.tensor(normalize(tenure_months, monthly_cents, tickets), dtype=torch.float64)
    return float(torch.sigmoid(x @ _w + _b))


def label(tenure_months: int, monthly_cents: int, tickets: int) -> str:
    return "churn" if score(tenure_months, monthly_cents, tickets) >= 0.5 else "stay"
