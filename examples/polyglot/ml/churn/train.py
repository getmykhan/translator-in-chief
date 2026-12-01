"""Fit the churn weights on a small synthetic set and write weights.json."""
import json
from pathlib import Path

import torch
from features import normalize

torch.manual_seed(7)
rows = [(t, m, k) for t in (1, 6, 12, 36, 60) for m in (1500, 4500, 9000) for k in (0, 2, 5, 10)]
x = torch.tensor([normalize(*r) for r in rows], dtype=torch.float64)
y = torch.tensor([1.0 if r[2] >= 5 or r[0] < 6 else 0.0 for r in rows], dtype=torch.float64)
w = torch.zeros(3, dtype=torch.float64, requires_grad=True)
b = torch.zeros((), dtype=torch.float64, requires_grad=True)
optimizer = torch.optim.SGD([w, b], lr=0.5)
for _ in range(500):
    optimizer.zero_grad()
    loss = torch.nn.functional.binary_cross_entropy_with_logits(x @ w + b, y)
    loss.backward()
    optimizer.step()
weights = {"w": [round(v, 6) for v in w.tolist()], "b": round(b.item(), 6)}
(Path(__file__).parent / "weights.json").write_text(json.dumps(weights) + "\n")
