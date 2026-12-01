# ML inference (torch, scikit-learn, numpy)

Unit kind: `module`. Float answers compare with a tolerance.

## Stays native

Training: code that calls `.backward(`, `optimizer.step(` or `.fit(`. `chief plan` exempts it on its own with a reason. Exported weights are the hand-off.

## Ports

Inference: feature code and the forward pass, reading the exported weights file.

## Compare options

`"compare": {"rel_tol": 1e-12}` for float64 results. Without it, torch's summation order shows up as last-bit mismatches.

## Packages (Rust)

`python:torch` maps to `candle-core`. `python:sklearn` maps to `linfa`. `python:numpy` maps to `ndarray`. For plain linear models, std arithmetic on `Vec<f64>` needs no crate.

## Runtime

Units that import torch run in the image built from `docker/e2e.Dockerfile`.

## Traps

| Source behavior | Port must | Note |
|---|---|---|
| `x @ w` sums in torch's own order | compare with `rel_tol: 1e-12` | exact match is not available |
| float32 tensors | use `dtype=torch.float64` end to end in the source | both sides then read identical inputs |
| Weights as floats | round to 6 digits in `weights.json` | both sides parse the same numbers |
| `weights.json` read by the unit | list it under `assets` in `unit.json` | else editing it leaves the unit stale unnoticed |
| Importing torch prints a NumPy warning on stderr | ignore it | harmless when numpy is not installed |
| Feature code feeds the model | port features first | the plan edge puts them first in `chief next` |
