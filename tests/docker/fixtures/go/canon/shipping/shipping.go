// Package shipping is a Go port of py/shipping.py.
package shipping

import "fmt"

var rates = map[string]int64{"standard": 499, "express": 1299}

// QuoteError mirrors the source's QuoteError; Kind() is what chief compares.
type QuoteError struct{ msg string }

func (e *QuoteError) Error() string { return e.msg }
func (e *QuoteError) Kind() string  { return "QuoteError" }

func QuoteCents(weightGrams int64, speed string) (int64, error) {
	if weightGrams <= 0 {
		return 0, &QuoteError{"weight must be positive"}
	}
	rate, ok := rates[speed]
	if !ok {
		return 0, &QuoteError{fmt.Sprintf("unknown speed %q", speed)}
	}
	extra := int64(0)
	if over := weightGrams - 1000; over > 0 {
		extra = (over + 499) / 500 // ceiling division
	}
	return rate + 85*extra, nil
}

func Parcels(weightGrams, maxGrams int64) ([]int64, error) {
	if maxGrams <= 0 {
		return nil, &QuoteError{"max_grams must be positive"}
	}
	full, rest := weightGrams/maxGrams, weightGrams%maxGrams
	if rest < 0 { // Go truncates toward zero; Python's divmod floors, and maxGrams is positive here
		full, rest = full-1, rest+maxGrams
	}
	var out []int64
	for i := int64(0); i < full; i++ {
		out = append(out, maxGrams)
	}
	if rest != 0 {
		out = append(out, rest)
	}
	return out, nil
}
