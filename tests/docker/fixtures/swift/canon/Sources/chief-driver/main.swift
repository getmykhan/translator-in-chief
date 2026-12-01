// chief driver (wire protocol v2): lets `chief verify` call this package.
// Run as `swift run -q chief-driver UNIT`. Edit the dispatch table; leave the plumbing alone.
// Destination only: there is no list mode. To record from Swift, see README checklist item 6.
import Foundation
import Shipping // your modules

// ---- dispatch table: edit this part ----

/// One public function: decoded arguments in, the value out. Throw the source's error (give it a `kind`).
typealias Call = ([Any]) throws -> Any

/// The key is the name on the wire: "unit.function", named the way the other side names its functions.
let fns: [String: Call] = [
    "shipping.quote_cents": { a in try quoteCents(try int(a, 0), try str(a, 1)) },
    "shipping.parcels": { a in try parcels(try int(a, 0), try int(a, 1)) },
]

/// A class scenario constructs once, then runs each op against the same object. Return its methods as closures
/// that capture the object, for example `{ a in let o = Bucket(try int(a, 0)); return ["take": { b in o.take(try int(b, 0)) }] }`.
let classes: [String: ([Any]) throws -> [String: Call]] = [:]

/// Each error type the port throws conforms here; its `kind` property already names the source's exception class.
extension QuoteError: ChiefKind {}

// ---- plumbing: leave as is ----

struct ArgError: Error {}

/// An error type that conforms to this reports its `kind` (name it like the source's exception class); any other error reports "Error".
protocol ChiefKind { var kind: String { get } }

func kindOf(_ e: Error) -> String { (e as? ChiefKind)?.kind ?? "Error" }

/// Swift's Int is 64-bit and a trapping overflow cannot be caught: the process dies and chief reports a failed driver.
/// Use &+ &- &* or addingReportingOverflow in the port where the source's ints can grow past 2^63.
func int(_ a: [Any], _ i: Int) throws -> Int {
    guard i < a.count else { throw ArgError() }
    if let m = a[i] as? [String: Any], let s = m["$int"] as? String, let n = Int(s) { return n }
    guard let n = a[i] as? Int else { throw ArgError() }
    return n
}

func str(_ a: [Any], _ i: Int) throws -> String {
    guard i < a.count, let s = a[i] as? String else { throw ArgError() }
    return s
}

let maxSafe = (1 << 53) - 1

/// Integers beyond ±(2^53-1) travel as {"$int": "..."}, non-finite floats as {"$float": ...}.
func enc(_ x: Any) -> Any {
    switch x {
    case let n as Int: return n > maxSafe || n < -maxSafe ? ["$int": String(n)] : n
    case let d as Double:
        if d.isNaN { return ["$float": "nan"] }
        if d.isInfinite { return ["$float": d < 0 ? "-inf" : "inf"] }
        return d
    case let a as [Any]: return a.map(enc)
    case let m as [String: Any]: return m.mapValues(enc)
    default: return x
    }
}

func invoke(_ f: Call, _ a: [Any]) -> [String: Any] {
    do { return ["ok": enc(try f(a))] } catch is ArgError { return ["err": "chief:panic"] } catch { return ["err": kindOf(error)] }
}

func answer(_ unit: String, _ req: [String: Any]) -> [String: Any] {
    let args = req["args"] as? [Any] ?? []
    if let fn = req["fn"] as? String {
        guard let f = fns[unit + "." + fn] else { return ["err": "chief:missing:" + fn] }
        return invoke(f, args)
    }
    guard let cls = req["new"] as? String else { return ["err": "chief:protocol"] }
    guard let ctor = classes[unit + "." + cls] else { return ["err": "chief:missing:" + cls] }
    var methods: [String: Call] = [:]
    let made = invoke({ a in methods = try ctor(a); return NSNull() }, args)
    if made["err"] != nil { return made }
    var steps: [Any] = []
    for op in req["ops"] as? [Any] ?? [] {
        guard let pair = op as? [Any], pair.count == 2, let name = pair[0] as? String, let a = pair[1] as? [Any] else {
            steps.append(["err": "chief:panic"]); continue
        }
        steps.append(methods[name].map { invoke($0, a) } ?? ["err": "chief:missing:" + name])
    }
    return ["ok": steps]
}

// Answers go to the saved real stdout; whatever the code under test prints lands on stderr.
let realOut = FileHandle(fileDescriptor: dup(1))
dup2(2, 1)

func emit(_ obj: [String: Any]) {
    // An invalid object makes JSONSerialization raise an exception Swift cannot catch, so check first.
    let safe = JSONSerialization.isValidJSONObject(obj) ? obj : ["err": "chief:unencodable"]
    let data = (try? JSONSerialization.data(withJSONObject: safe, options: [.withoutEscapingSlashes])) ?? Data("{\"err\":\"chief:unencodable\"}".utf8)
    realOut.write(data + Data("\n".utf8)) // unbuffered: flushed per answer
}

let unit = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : ProcessInfo.processInfo.environment["CHIEF_UNIT"] ?? ""
var elapsed: UInt64 = 0
while let line = readLine() {
    if line.isEmpty { continue }
    let start = DispatchTime.now().uptimeNanoseconds
    var ans: [String: Any] = ["err": "chief:protocol"]
    if let obj = (try? JSONSerialization.jsonObject(with: Data(line.utf8))) as? [String: Any] { ans = answer(unit, obj) }
    elapsed += DispatchTime.now().uptimeNanoseconds - start
    emit(ans)
}
emit(["$elapsed_ns": elapsed])
