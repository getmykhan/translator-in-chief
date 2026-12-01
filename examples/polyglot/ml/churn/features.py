"""Churn features: three account signals scaled to roughly 0..1."""


def normalize(tenure_months: int, monthly_cents: int, tickets: int) -> list:
    return [tenure_months / 60, monthly_cents / 10000, min(tickets, 10) / 10]
