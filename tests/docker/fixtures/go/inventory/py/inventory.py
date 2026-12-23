"""Python translation of go/inventory/inventory.go."""


class StockError(Exception):
    pass


def pack(total: int, size: int) -> list:
    if size <= 0:
        raise StockError("size must be positive")
    full, rest = divmod(max(total, 0), size)
    return [size] * full + ([rest] if rest else [])


def reorder(stock: int, minimum: int, per_pack: int) -> int:
    if per_pack <= 0:
        raise StockError("per_pack must be positive")
    return max(0, -(-(minimum - stock) // per_pack))


def double_big(n: int) -> int:
    if n > 2**63 // 2 - 1 or n < -(2**63) // 2:
        raise StockError("overflow")
    return n * 2


class Bin:
    def __init__(self, capacity: int):
        if capacity <= 0:
            raise StockError("capacity must be positive")
        self.capacity, self._level = capacity, 0

    def add(self, n: int) -> int:
        if n < 0 or self._level + n > self.capacity:
            raise StockError("does not fit")
        self._level += n
        return self._level

    def remove(self, n: int) -> int:
        if n < 0 or n > self._level:
            raise StockError("not enough stock")
        self._level -= n
        return self._level

    def level(self) -> int:
        return self._level

    def split(self) -> "Bin":
        return Bin(self.capacity)


def open_bin(capacity: int) -> Bin:
    return Bin(capacity)


class Item:
    def __init__(self, sku: str, qty: int):
        self.sku, self.qty, self._note = sku, qty, "internal"


def stock(sku: str, qty: int) -> Item:
    return Item(sku, qty)
