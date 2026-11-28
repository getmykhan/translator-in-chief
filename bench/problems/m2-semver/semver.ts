// Version checks for the plugin marketplace. Precedence follows semver 2.0.0.

export class InvalidVersion extends Error {}

interface Parsed {
  major: number;
  minor: number;
  patch: number;
  pre: (string | number)[];
}

const VERSION =
  /^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/;

function parse(v: string): Parsed {
  const m = VERSION.exec(v.trim());
  if (!m) throw new InvalidVersion(v);
  const pre = m[4] ? m[4].split('.').map((id) => (/^\d+$/.test(id) ? Number(id) : id)) : [];
  return { major: Number(m[1]), minor: Number(m[2]), patch: Number(m[3]), pre };
}

export function compare(a: string, b: string): number {
  const x = parse(a);
  const y = parse(b);
  for (const k of ['major', 'minor', 'patch'] as const) {
    if (x[k] !== y[k]) return x[k] < y[k] ? -1 : 1;
  }
  if (x.pre.length === 0 || y.pre.length === 0) {
    // A release outranks its own prereleases.
    return x.pre.length === y.pre.length ? 0 : x.pre.length === 0 ? 1 : -1;
  }
  for (let i = 0; i < Math.max(x.pre.length, y.pre.length); i++) {
    const p = x.pre[i];
    const q = y.pre[i];
    if (p === undefined) return -1;
    if (q === undefined) return 1;
    if (p === q) continue;
    if (typeof p === 'number' && typeof q === 'number') return p < q ? -1 : 1;
    if (typeof p === 'number') return -1;
    if (typeof q === 'number') return 1;
    return p < q ? -1 : 1;
  }
  return 0;
}

export function satisfies(version: string, range: string): boolean {
  return range.split('||').some((alt) => alt.trim().split(/\s+/).every((c) => test(version, c)));
}

function test(version: string, comparator: string): boolean {
  if (comparator === '' || comparator === '*') return true;
  const m = /^(\^|~|>=|<=|>|<|=)?(.+)$/.exec(comparator)!;
  const op = m[1] ?? '=';
  const c = compare(version, m[2]);
  switch (op) {
    case '=':
      return c === 0;
    case '>':
      return c > 0;
    case '>=':
      return c >= 0;
    case '<':
      return c < 0;
    case '<=':
      return c <= 0;
    case '~': {
      const t = parse(m[2]);
      return c >= 0 && compare(version, `${t.major}.${t.minor + 1}.0-0`) < 0;
    }
    case '^': {
      const t = parse(m[2]);
      const upper = t.major > 0 ? `${t.major + 1}.0.0-0` : t.minor > 0 ? `0.${t.minor + 1}.0-0` : `0.0.${t.patch + 1}-0`;
      return c >= 0 && compare(version, upper) < 0;
    }
  }
  return false;
}
