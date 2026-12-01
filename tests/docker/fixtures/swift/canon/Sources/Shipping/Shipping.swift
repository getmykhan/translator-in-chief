// Shipping quotes for the checkout page: a port of py/shipping.py.

/// Thrown where the source raises QuoteError; the driver reports `kind`.
public struct QuoteError: Error {
    public let kind = "QuoteError"
    public init() {}
}

let rates = ["standard": 499, "express": 1299]

// Swift's / and % truncate toward zero; Python's // and % floor. Port with these.
func floorDiv(_ a: Int, _ b: Int) -> Int {
    let q = a / b
    return (a % b != 0 && (a < 0) != (b < 0)) ? q - 1 : q
}
func floorMod(_ a: Int, _ b: Int) -> Int { a - floorDiv(a, b) * b }

/// Flat rate per speed, plus 85 cents for each started 500 g above the first kilogram.
public func quoteCents(_ weightGrams: Int, _ speed: String) throws -> Int {
    if weightGrams <= 0 { throw QuoteError() }
    guard let rate = rates[speed] else { throw QuoteError() }
    let extra = max(0, -floorDiv(-(weightGrams - 1000), 500))
    return rate + 85 * extra
}

/// Split a shipment into full parcels plus the remainder.
public func parcels(_ weightGrams: Int, _ maxGrams: Int) throws -> [Int] {
    if maxGrams <= 0 { throw QuoteError() }
    let full = floorDiv(weightGrams, maxGrams)
    let rest = floorMod(weightGrams, maxGrams)
    return Array(repeating: maxGrams, count: max(0, full)) + (rest != 0 ? [rest] : [])
}
