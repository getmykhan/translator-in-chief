// Package inventory is the Go source side of the source-recording test; py/inventory.py is its translation.
package inventory

import "math"

// StockError is raised for impossible quantities; Kind() is what chief records.
type StockError struct{ msg string }

func (e *StockError) Error() string { return e.msg }
func (e *StockError) Kind() string  { return "StockError" }

// Pack splits total units into full packs of size plus the remainder; nothing to pack gives a nil slice.
func Pack(total, size int64) ([]int64, error) {
	if size <= 0 {
		return nil, &StockError{"size must be positive"}
	}
	var out []int64
	for ; total >= size; total -= size {
		out = append(out, size)
	}
	if total > 0 {
		out = append(out, total)
	}
	return out, nil
}

// Reorder is how many whole packs to buy to reach minimum.
func Reorder(stock, minimum, perPack int64) (int64, error) {
	if perPack <= 0 {
		return 0, &StockError{"perPack must be positive"}
	}
	need := minimum - stock
	if need <= 0 {
		return 0, nil
	}
	return (need + perPack - 1) / perPack, nil
}

// DoubleBig doubles n; a result outside int64 is an error. It exists to carry integers beyond 2^53.
func DoubleBig(n int64) (int64, error) {
	if n > math.MaxInt64/2 || n < math.MinInt64/2 {
		return 0, &StockError{"overflow"}
	}
	return n * 2, nil
}

// Bin holds stock up to a capacity.
type Bin struct{ capacity, level int64 }

func NewBin(capacity int64) (*Bin, error) {
	if capacity <= 0 {
		return nil, &StockError{"capacity must be positive"}
	}
	return &Bin{capacity: capacity}, nil
}

func (b *Bin) Add(n int64) (int64, error) {
	if n < 0 || b.level+n > b.capacity {
		return 0, &StockError{"does not fit"}
	}
	b.level += n
	return b.level, nil
}

func (b *Bin) Remove(n int64) (int64, error) {
	if n < 0 || n > b.level {
		return 0, &StockError{"not enough stock"}
	}
	b.level -= n
	return b.level, nil
}

func (b *Bin) Level() int64 { return b.level }

// OpenBin is the factory callers use; it hands back a Bin.
func OpenBin(capacity int64) (*Bin, error) { return NewBin(capacity) }

// Split hands back a new, empty Bin with the same capacity.
func (b *Bin) Split() *Bin { return &Bin{capacity: b.capacity} }

// Item is a plain value: chief sends its exported fields, named by their json tags.
type Item struct {
	Sku  string `json:"sku"`
	Qty  int64  `json:"qty"`
	note string
}

// Stock describes a stock line.
func Stock(sku string, qty int64) Item { return Item{Sku: sku, Qty: qty, note: "internal"} }
