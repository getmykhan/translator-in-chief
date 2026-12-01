// Package inventory is the warehouse team's stock bookkeeping.
package inventory

// StockError is a refused reservation; Kind() is what chief records ("BadQty" or "InsufficientStock").
type StockError struct{ kind, msg string }

func (e *StockError) Error() string { return e.msg }
func (e *StockError) Kind() string  { return e.kind }

// Available is the units on hand for sku; an unknown sku has none.
func Available(stock map[string]int, sku string) int {
	return stock[sku]
}

// Reserve takes qty of sku out of stock and returns the new stock; the input map is untouched.
func Reserve(stock map[string]int, sku string, qty int) (map[string]int, error) {
	if qty < 1 {
		return nil, &StockError{"BadQty", "bad qty"}
	}
	if stock[sku] < qty {
		return nil, &StockError{"InsufficientStock", "insufficient stock"}
	}
	out := make(map[string]int, len(stock))
	for k, v := range stock {
		out[k] = v
	}
	out[sku] -= qty
	return out, nil
}
