#!/usr/bin/env node
// chief driver for JavaScript and TypeScript modules (wire protocol v2, see skills/chief-translate/references/protocol.md).
//
// Usage: node node_driver.mjs MODULE.ts < calls.jsonl > results.jsonl
// TypeScript runs through Node's built-in type stripping (Node 22.18+ / 23.6+).
// CHIEF_MODE=list prints the module's exported functions and classes instead.
import { createInterface } from 'node:readline';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const MAX_SAFE = BigInt(Number.MAX_SAFE_INTEGER);
const out = (obj) => process.stdout.write(JSON.stringify(obj) + '\n');
// Prints from the code under test must not corrupt the protocol.
for (const k of ['log', 'info', 'debug', 'warn']) console[k] = (...a) => console.error(...a);

const TYPED = {
  f32: Float32Array, f64: Float64Array, i8: Int8Array, i16: Int16Array, i32: Int32Array, i64: BigInt64Array,
  u8: Uint8Array, u16: Uint16Array, u32: Uint32Array, u64: BigUint64Array,
};
const DTYPE = new Map(Object.entries(TYPED).map(([name, C]) => [C, name]));
DTYPE.set(Uint8ClampedArray, 'u8');

function tensorIn({ dtype, shape, data }) {
  const b = Buffer.from(data, 'base64');
  const raw = b.buffer.slice(b.byteOffset, b.byteOffset + b.length); // copy: typed arrays need alignment
  const flat = dtype === 'bool' ? Array.from(new Uint8Array(raw), Boolean) : new TYPED[dtype](raw);
  if (shape.length === 1) return flat;
  let nested = Array.from(flat);
  for (const n of shape.slice(1).reverse()) {
    const next = [];
    for (let i = 0; i < nested.length; i += n) next.push(nested.slice(i, i + n));
    nested = next;
  }
  return nested;
}

function dec(v) {
  if (Array.isArray(v)) return v.map(dec);
  if (v === null || typeof v !== 'object') return v;
  const keys = Object.keys(v);
  if (keys.length === 1) {
    if ('$int' in v) return BigInt(v.$int);
    if ('$float' in v) return { nan: NaN, inf: Infinity, '-inf': -Infinity }[v.$float];
    if ('$dec' in v) return v.$dec;
    if ('$bytes' in v) return Uint8Array.from(Buffer.from(v.$bytes, 'base64'));
    if ('$time' in v) return new Date(/(?:[Zz]|[+-]\d\d(?::?\d\d)?)$/.test(v.$time) ? v.$time : v.$time + 'Z'); // naive means UTC
    if ('$date' in v) return v.$date;
    if ('$map' in v) return new Map(v.$map.map(([k, x]) => [dec(k), dec(x)]));
    if ('$tensor' in v) return tensorIn(v.$tensor);
    if ('$table' in v) return v.$table.rows.map((r) => Object.fromEntries(v.$table.columns.map((c, i) => [c, dec(r[i])])));
  }
  return Object.fromEntries(keys.map((k) => [k, dec(v[k])]));
}

function enc(x) {
  if (x === undefined || x === null) return null;
  switch (typeof x) {
    case 'number':
      if (Number.isNaN(x)) return { $float: 'nan' };
      if (!Number.isFinite(x)) return { $float: x > 0 ? 'inf' : '-inf' };
      return x;
    case 'bigint':
      return x >= -MAX_SAFE && x <= MAX_SAFE ? Number(x) : { $int: x.toString() };
    case 'string':
    case 'boolean':
      return x;
    case 'object':
      if (Array.isArray(x)) return x.map(enc);
      if (x instanceof Uint8Array) return { $bytes: Buffer.from(x).toString('base64') };
      if (x instanceof Set) return [...x].map(enc);
      if (x instanceof Date) return { $time: x.toISOString() };
      if (ArrayBuffer.isView(x) && DTYPE.has(x.constructor)) {
        const data = Buffer.from(x.buffer, x.byteOffset, x.byteLength).toString('base64');
        return { $tensor: { dtype: DTYPE.get(x.constructor), shape: [x.length], data } };
      }
      if (x instanceof Map) {
        if ([...x.keys()].some((k) => typeof k !== 'string')) return { $map: [...x].map(([k, v]) => [enc(k), enc(v)]) };
        return Object.fromEntries([...x].map(([k, v]) => [k, enc(v)]));
      }
      return Object.fromEntries(Object.entries(x).map(([k, v]) => [k, enc(v)]));
    default:
      throw new TypeError(typeof x);
  }
}

const kind = (e) => (e != null && e.constructor && e.constructor.name) || 'throw';
let elapsedNs = 0n;

async function invoke(fn, args) {
  const start = process.hrtime.bigint();
  let result;
  try {
    result = await fn(...dec(args));
  } catch (e) {
    return { err: kind(e) };
  } finally {
    elapsedNs += process.hrtime.bigint() - start;
  }
  try {
    return { ok: enc(result) };
  } catch (e) {
    return { err: `chief:unencodable:${e.message}` };
  }
}

async function call(mod, req) {
  const name = req.new ?? req.fn;
  const target = mod[name];
  if (typeof target !== 'function') return { err: `chief:missing:${name}` };
  if (req.new === undefined) return invoke(target, req.args ?? []);
  let obj;
  const made = await invoke((...a) => void (obj = new target(...a)), req.args ?? []);
  if ('err' in made) return made;
  const steps = [];
  for (const [method, args] of req.ops ?? []) {
    const fn = obj[method];
    steps.push(typeof fn === 'function' ? await invoke(fn.bind(obj), args) : { err: `chief:missing:${method}` });
  }
  return { ok: steps };
}

const isClass = (f) => /^class[\s{]/.test(Function.prototype.toString.call(f));

function listing(mod) {
  const functions = {};
  const classes = {};
  for (const [name, v] of Object.entries(mod)) {
    // a CommonJS `module.exports = fn` also shows up as 'module.exports', the same function as default
    if (typeof v !== 'function' || name.startsWith('_') || name === 'module.exports') continue;
    if (!isClass(v)) {
      functions[name] = Array.from({ length: v.length }, (_, i) => ({ name: `arg${i}`, spec: 'TODO' }));
      continue;
    }
    if (v.prototype instanceof Error) continue; // error types travel as error kinds
    const methods = {};
    for (const m of Object.getOwnPropertyNames(v.prototype)) {
      const d = Object.getOwnPropertyDescriptor(v.prototype, m);
      if (m === 'constructor' || m.startsWith('_') || typeof d.value !== 'function') continue;
      methods[m] = Array.from({ length: d.value.length }, (_, i) => ({ name: `arg${i}`, spec: 'TODO' }));
    }
    classes[name] = { new: Array.from({ length: v.length }, (_, i) => ({ name: `arg${i}`, spec: 'TODO' })), methods };
  }
  return { functions, classes };
}

const mod = await import(pathToFileURL(resolve(process.argv[2])).href);
if (process.env.CHIEF_MODE === 'list') {
  out(listing(mod));
} else {
  for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
    if (line.trim()) out(await call(mod, JSON.parse(line)));
  }
  out({ $elapsed_ns: Number(elapsedNs) });
}
