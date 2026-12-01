# Translation traps

Checked against real ports. Each row is a behavior that compiles fine in the target and still answers differently. Your recorded cases should include an input that exercises every row relevant to your module.

## Numbers

| Source behavior | Naive target | Match it with |
|---|---|---|
| Python `//`, `%`, `divmod` floor toward -inf; `%` takes the divisor's sign | Rust/JS/Go `/` `%` truncate | `div_euclid`/`rem_euclid` only when the divisor is positive; otherwise floor by hand |
| Python float `//` and `%` (`1 // 0.1 == 9.0`) | `(a / b).floor()` gives 10.0 | compute through `fmod` the way CPython's `float_divmod` does |
| Python `round()` and `round(x, n)` round half to even on the exact binary value | `f64::round` rounds half away from zero; `(x * 1e6).round() / 1e6` drifts | `f64::round_ties_even`; for `n` digits, format with `{:.n}` and parse back |
| Python ints never overflow | `i64` wraps or panics; `abs(i64::MIN)` overflows | big integers, `checked_*`, `unsigned_abs` |
| Python `/` of two ints is correctly rounded even for huge ints | convert each to f64, then divide | big-rational division, or error out exactly where Python raises `OverflowError` |
| Python `x / 0.0` raises `ZeroDivisionError`; `10.0 ** 400` raises `OverflowError`; `1e308 * 10` is `inf` | IEEE gives inf or NaN everywhere | check before the operation |
| Python compares int and float exactly (`2**53 + 1 > 2.0**53`) | casting the int to f64 | compare in big integers when the float is integral |
| JS `Number(s)` accepts `""` (0), `" 5 "`, `"0x1F"`, `"1e1"` | `str::parse` rejects all four | port the exact accepted grammar |
| JS numbers lose precision past 2^53, so distinct big strings can compare equal | `u64` keeps them distinct | parse into f64 when the source does |
| JS `toFixed(n)` breaks exact ties away from zero (`(0.25).toFixed(1)` is `"0.3"`) | Rust `{:.n}` breaks exact ties to even (`"0.2"`) | round the exact decimal expansion by hand |
| Python `Decimal()` accepts whitespace, `_`, exponents, signs; keeps `-0.00` | decimal crates reject or normalize | test the parser on those inputs first |

## Text

| Source behavior | Naive target | Match it with |
|---|---|---|
| JS string offsets and `.length` count UTF-16 code units | Rust indexes bytes; `.chars()` counts code points | keep a `Vec<u16>` or convert offsets at the boundary |
| JS `slice(0, -2)` counts from the end; `slice` clamps | Rust slicing panics | clamp and resolve negatives by hand |
| JS regex `\d`, `\w`, `\b` are ASCII-only without the `u` flag; `\s` and `trim()` include U+FEFF and exclude U+0085 | Rust `regex` classes are Unicode; `char::is_whitespace`, `trim()` and `split_whitespace()` do the opposite on both | `(?-u:\d)` or explicit ASCII classes; split and trim on the exact JS set |
| Python `str.isdigit()` accepts superscripts and other scripts' digits; `int()` accepts only decimal digits from any script | `char::is_ascii_digit` or `is_numeric` | Unicode general-category checks that mirror each Python call |
| Python `.lower()`/`.upper()` and JS `toLowerCase()` use full case mapping (`"ß".upper() == "SS"`) | per-char mapping | `to_lowercase()`/`to_uppercase()` on the whole string |
| An edit inside a surrogate pair leaves a lone surrogate | Rust `String` cannot hold it | report it; with the developer's OK, declare `"compare": {"lone_surrogates": "replace"}` and use `String::from_utf16_lossy` |

## Control flow and data

| Source behavior | Naive target | Match it with |
|---|---|---|
| Python `and`/`or` return an operand; bools are ints (`True + 1 == 2`) | separate bool type | model a value enum that keeps Python's coercions |
| Python dict and JS object keep insertion order | `HashMap` iteration order is random | `Vec` of pairs or an ordered map when order is observable |
| Python `sorted` and JS `Array.prototype.sort` are stable | `sort_unstable` | `sort`/`sort_by` |
| JS `Array.includes`, `===` on NaN, `-0` | Rust `==` on f64 | match the source's equality explicitly |
| Python `min`/`max` with NaN return whichever comparison lets through | `f64::min` ignores NaN | test NaN in both argument positions |
| Validation that raises before mutating state | mutating first, then checking | keep the source's order of checks and writes |

## Go

| Source behavior | Naive target | Match it with |
|---|---|---|
| Python `//`, `%`, `divmod` floor; JS `%` truncates like Go's, so a JS source ports `%` as is | Go `/` and `%` truncate toward zero (`-5 / 3 == -1`, `-5 % 3 == -2`) | when `r := a % b` is negative and `b` is positive, use `q - 1` and `r + b`; handle a negative `b` by hand |
| Python `len(s)` counts code points; JS `.length` counts UTF-16 units | Go `len(s)` counts bytes | `utf8.RuneCountInString`, or `utf16.Encode([]rune(s))` for JS |
| Python `round()` is half to even | `math.Round` rounds half away from zero | `math.RoundToEven` |
| An empty Python list or JS array encodes as `[]` | a nil Go slice encodes as `null` | the driver's `enc` turns nil slices into `[]`; in your own code, `make([]T, 0)` |
| Python ints never overflow | Go `int` wraps silently at 2^63 | `math/big`, or check before adding and multiplying |
| Python dicts and JS objects keep insertion order | Go map iteration order is random | a slice of key and value pairs, or sort the keys when order is observable |
| Python `datetime` and JS `Date` have no zero value | `time.Time{}` is year 1 and a nil `*time.Time` is null | return a pointer and encode nil as null, or pass the instant in as an argument |

## C and C++ (as the source)

| Source behavior | Naive target | Match it with |
|---|---|---|
| Signed overflow is undefined, so C code usually guards or saturates (`LLONG_MAX`), and an unguarded case is a latent bug | Python ints never overflow, so the port answers differently past the guard | port the guard exactly; record inputs at and beyond the limit, and build the source with `-fsanitize=undefined -fno-sanitize-recover=undefined` |
| `/` and `%` truncate toward zero: `-7 / 2` is `-3`, `-7 % 2` is `-1` | Python `//` and `%` floor: `-4` and `1` | take `abs`, divide, restore the sign; record negative operands |
| `round` rounds half away from zero: `round(2.5)` is `3` | Python `round(2.5)` is `2` (half to even) | `math.floor(abs(x) + 0.5)` with the sign restored; record `.5` inputs |
| `char` is signed on x86 and unsigned on ARM; `c >= 0x80` and `isdigit(c)` depend on it | a Python `str` compares code points | decide on the source's behavior for bytes above 127 and record a non-ASCII input |
| `strlen`, `strcmp` and every `char *` API stop at NUL | a Python `str` holds NUL like any character | keep NUL out of the input spec, or port the truncation |
| Failure is a return code, `NULL` or `errno`, not an exception | the port raises (or does not) by its own rules | map each code to one exception class in the driver, and raise that class in the port |
| `strlen` and indexing count bytes of UTF-8 | Python `len` counts code points | count bytes (`len(s.encode())`) where the source does |
