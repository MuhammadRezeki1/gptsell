"""One fixed rupiah markup per supplier unit."""

MARKUP_IDR = 10_000


def selling_price_idr(cost_idr: int | None) -> int | None:
    return None if cost_idr is None else cost_idr + MARKUP_IDR
