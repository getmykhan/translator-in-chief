// chief driver (wire protocol v2): lets `chief verify` and `chief record` call this module.
// Run as `go run ./cmd/chief_driver UNIT`. Edit the dispatch table; leave the plumbing alone.
package main

import (
	"bufio"
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"os"
	"reflect"
	"strconv"
	"time"

	"canon/inventory"
)

// ---- dispatch table: edit this part ----

type call func(a []json.RawMessage) (any, error)

// Keys are the names on the wire: snake_case here because the Python side names its functions that way.
var fns = map[string]call{
	"inventory.pack": func(a []json.RawMessage) (any, error) {
		v, err := inventory.Pack(toInt(a[0]), toInt(a[1]))
		return v, err
	},
	"inventory.reorder": func(a []json.RawMessage) (any, error) {
		v, err := inventory.Reorder(toInt(a[0]), toInt(a[1]), toInt(a[2]))
		return v, err
	},
	"inventory.double_big": func(a []json.RawMessage) (any, error) {
		v, err := inventory.DoubleBig(toInt(a[0]))
		return v, err
	},
}

var classes = map[string]func(a []json.RawMessage) (map[string]call, error){
	"inventory.Bin": func(a []json.RawMessage) (map[string]call, error) {
		b, err := inventory.NewBin(toInt(a[0]))
		if err != nil {
			return nil, err
		}
		return map[string]call{
			"add":    func(a []json.RawMessage) (any, error) { v, err := b.Add(toInt(a[0])); return v, err },
			"remove": func(a []json.RawMessage) (any, error) { v, err := b.Remove(toInt(a[0])); return v, err },
			"level":  func(a []json.RawMessage) (any, error) { return b.Level(), nil },
		}, nil
	},
}

var listings = map[string]string{
	"inventory": `{"functions": {
  "pack": [{"name": "total", "spec": {"int": [-20, 200]}}, {"name": "size", "spec": {"int": [-2, 30]}}],
  "reorder": [{"name": "stock", "spec": {"int": [-20, 200]}}, {"name": "minimum", "spec": {"int": [-20, 200]}}, {"name": "per_pack", "spec": {"int": [-2, 30]}}],
  "double_big": [{"name": "n", "spec": {"int": [-20, 200]}}]
}, "classes": {"Bin": {"new": [{"name": "capacity", "spec": {"int": [-2, 50]}}],
  "methods": {"add": [{"name": "n", "spec": {"int": [-5, 30]}}], "remove": [{"name": "n", "spec": {"int": [-5, 30]}}], "level": []}}}}`,
}

// ---- plumbing: leave as is ----

// listingFor picks the unit's listing; an empty unit gets the only entry when there is exactly one,
// and an unknown unit gets an empty API.
func listingFor(unit string) string {
	if l, ok := listings[unit]; ok {
		return l
	}
	if unit == "" && len(listings) == 1 {
		for _, l := range listings {
			return l
		}
	}
	return `{"functions": {}, "classes": {}}`
}

// maxSafe is the largest integer JSON consumers read exactly; beyond it an int travels as {"$int": "..."}.
const maxSafe = 1<<53 - 1

func toInt(raw json.RawMessage) int64 {
	v := decode(raw)
	if m, ok := v.(map[string]any); ok {
		n, err := strconv.ParseInt(m["$int"].(string), 10, 64)
		if err != nil {
			panic("$int does not fit int64")
		}
		return n
	}
	n := v.(json.Number)
	if i, err := n.Int64(); err == nil {
		return i
	}
	f, err := n.Float64()
	if err != nil || f != math.Trunc(f) {
		panic("expected an integer")
	}
	return int64(f)
}

func toFloat(raw json.RawMessage) float64 {
	v := decode(raw)
	if m, ok := v.(map[string]any); ok {
		switch m["$float"] {
		case "nan":
			return math.NaN()
		case "inf":
			return math.Inf(1)
		case "-inf":
			return math.Inf(-1)
		}
		panic("expected a number")
	}
	f, err := v.(json.Number).Float64()
	if err != nil {
		panic(err)
	}
	return f
}

func toStr(raw json.RawMessage) string { return decode(raw).(string) }
func toBool(raw json.RawMessage) bool  { return decode(raw).(bool) }

func toBytes(raw json.RawMessage) []byte {
	b, err := base64.StdEncoding.DecodeString(decode(raw).(map[string]any)["$bytes"].(string))
	if err != nil {
		panic(err)
	}
	return b
}

func decode(raw json.RawMessage) any {
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var v any
	if err := d.Decode(&v); err != nil {
		panic(err)
	}
	return v
}

// enc turns a Go value into JSON-safe values: nil slices become [], big ints and non-finite floats get tags.
func enc(x any) any {
	if x == nil {
		return nil
	}
	if b, ok := x.([]byte); ok {
		return map[string]any{"$bytes": base64.StdEncoding.EncodeToString(b)}
	}
	v := reflect.ValueOf(x)
	switch v.Kind() {
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		return encInt(v.Int() > maxSafe || v.Int() < -maxSafe, strconv.FormatInt(v.Int(), 10), v.Int())
	case reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64:
		return encInt(v.Uint() > maxSafe, strconv.FormatUint(v.Uint(), 10), v.Uint())
	case reflect.Float32, reflect.Float64:
		f := v.Float()
		switch {
		case math.IsNaN(f):
			return map[string]any{"$float": "nan"}
		case math.IsInf(f, 1):
			return map[string]any{"$float": "inf"}
		case math.IsInf(f, -1):
			return map[string]any{"$float": "-inf"}
		}
		return f
	case reflect.Bool, reflect.String:
		return x
	case reflect.Slice, reflect.Array:
		out := make([]any, v.Len())
		for i := range out {
			out[i] = enc(v.Index(i).Interface())
		}
		return out
	case reflect.Map:
		if v.Type().Key().Kind() != reflect.String {
			panic(unencodable{v.Type().String()})
		}
		out := map[string]any{}
		for _, k := range v.MapKeys() {
			out[k.String()] = enc(v.MapIndex(k).Interface())
		}
		return out
	case reflect.Pointer, reflect.Interface:
		if v.IsNil() {
			return nil
		}
		return enc(v.Elem().Interface())
	}
	panic(unencodable{v.Type().String()})
}

func encInt(big bool, s string, n any) any {
	if big {
		return map[string]any{"$int": s}
	}
	return n
}

type unencodable struct{ typ string }

// invoke runs one call and answers it; a panic becomes {"err": "chief:panic"}.
func invoke(f call, a []json.RawMessage) (ans map[string]any) {
	defer func() {
		if r := recover(); r != nil {
			if u, ok := r.(unencodable); ok {
				ans = map[string]any{"err": "chief:unencodable:" + u.typ}
				return
			}
			ans = map[string]any{"err": "chief:panic"}
		}
	}()
	v, err := f(a)
	if err != nil {
		var k interface{ Kind() string }
		if errors.As(err, &k) {
			return map[string]any{"err": k.Kind()}
		}
		return map[string]any{"err": "Error"}
	}
	return map[string]any{"ok": enc(v)}
}

type request struct {
	Fn   string            `json:"fn"`
	New  string            `json:"new"`
	Args []json.RawMessage `json:"args"`
	Ops  []json.RawMessage `json:"ops"`
}

func answer(unit string, req request) map[string]any {
	if req.New == "" {
		f, ok := fns[unit+"."+req.Fn]
		if !ok {
			return map[string]any{"err": "chief:missing:" + req.Fn}
		}
		return invoke(f, req.Args)
	}
	ctor, ok := classes[unit+"."+req.New]
	if !ok {
		return map[string]any{"err": "chief:missing:" + req.New}
	}
	var methods map[string]call
	made := invoke(func(a []json.RawMessage) (any, error) {
		m, err := ctor(a)
		methods = m
		return nil, err
	}, req.Args)
	if _, failed := made["err"]; failed {
		return made
	}
	steps := []any{}
	for _, op := range req.Ops {
		var pair [2]json.RawMessage
		var name string
		var args []json.RawMessage
		if json.Unmarshal(op, &pair) != nil || json.Unmarshal(pair[0], &name) != nil || json.Unmarshal(pair[1], &args) != nil {
			steps = append(steps, map[string]any{"err": "chief:panic"})
		} else if m, ok := methods[name]; ok {
			steps = append(steps, invoke(m, args))
		} else {
			steps = append(steps, map[string]any{"err": "chief:missing:" + name})
		}
	}
	return map[string]any{"ok": steps}
}

func main() {
	unit := os.Getenv("CHIEF_UNIT")
	if len(os.Args) > 1 {
		unit = os.Args[1]
	}
	out := bufio.NewWriter(os.Stdout)
	os.Stdout = os.Stderr // prints from the code under test must not corrupt the protocol
	if os.Getenv("CHIEF_MODE") == "list" {
		var buf bytes.Buffer
		json.Compact(&buf, []byte(listingFor(unit)))
		fmt.Fprintln(out, buf.String())
		out.Flush()
		return
	}
	w := json.NewEncoder(out)
	w.SetEscapeHTML(false)
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 1<<20), 64<<20)
	var elapsed time.Duration
	for in.Scan() {
		if len(in.Bytes()) == 0 {
			continue
		}
		var req request
		start := time.Now()
		ans := map[string]any{"err": "chief:protocol"}
		if json.Unmarshal(in.Bytes(), &req) == nil {
			ans = answer(unit, req)
		}
		elapsed += time.Since(start)
		w.Encode(ans)
		out.Flush()
	}
	if err := in.Err(); err != nil { // e.g. a request line over 64 MiB: answer it, say why, and fail
		w.Encode(map[string]any{"err": "chief:protocol"})
		out.Flush()
		fmt.Fprintln(os.Stderr, "chief driver: cannot read request:", err)
		os.Exit(1)
	}
	w.Encode(map[string]any{"$elapsed_ns": elapsed.Nanoseconds()})
	out.Flush()
}
