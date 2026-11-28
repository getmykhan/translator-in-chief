// Next run times for 5-field cron expressions, in UTC.
// Fields: minute hour day-of-month month day-of-week.
// Supports *, lists, ranges, steps, and JAN-DEC / SUN-SAT names. Day-of-week 7 is Sunday too.

export class CronError extends Error {}

interface Field {
  name: string;
  min: number;
  max: number;
  names?: string[];
}

const FIELDS: Field[] = [
  { name: 'minute', min: 0, max: 59 },
  { name: 'hour', min: 0, max: 23 },
  { name: 'day', min: 1, max: 31 },
  { name: 'month', min: 1, max: 12, names: ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'] },
  { name: 'weekday', min: 0, max: 7, names: ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'] },
];

function value(text: string, f: Field): number {
  const i = f.names ? f.names.indexOf(text.toUpperCase()) : -1;
  const v = i >= 0 ? i + (f.name === 'month' ? 1 : 0) : Number(text);
  if (!Number.isInteger(v) || v < f.min || v > f.max) throw new CronError(`${text} is out of range for ${f.name}`);
  return v;
}

function parseField(text: string, f: Field): Set<number> {
  const out = new Set<number>();
  for (const part of text.split(',')) {
    const [rangeText, stepText] = part.split('/');
    const step = stepText === undefined ? 1 : Number(stepText);
    if (!Number.isInteger(step) || step < 1) throw new CronError(`bad step in ${part}`);
    let lo: number;
    let hi: number;
    if (rangeText === '*') {
      lo = f.min;
      hi = f.max;
    } else {
      const [a, b] = rangeText.split('-');
      lo = value(a, f);
      hi = b === undefined ? (stepText === undefined ? lo : f.max) : value(b, f);
    }
    if (lo > hi) throw new CronError(`range ${part} runs backwards`);
    for (let v = lo; v <= hi; v += step) out.add(f.name === 'weekday' && v === 7 ? 0 : v);
  }
  return out;
}

export function nextRuns(expr: string, fromEpochSeconds: number, count: number): number[] {
  const parts = expr.trim().split(/\s+/);
  if (parts.length !== 5) throw new CronError('expected 5 fields');
  const [minutes, hours, days, months, weekdays] = parts.map((p, i) => parseField(p, FIELDS[i]));
  // Vixie cron: when both day fields are restricted, a day matching either one runs.
  const domRestricted = !parts[2].startsWith('*');
  const dowRestricted = !parts[4].startsWith('*');
  const runs: number[] = [];
  let t = new Date(Math.floor(fromEpochSeconds / 60) * 60_000 + 60_000);
  const limit = t.getTime() + 5 * 366 * 86_400_000; // give up after about five years
  while (runs.length < count && t.getTime() <= limit) {
    if (!months.has(t.getUTCMonth() + 1)) {
      t = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth() + 1, 1));
      continue;
    }
    const dom = days.has(t.getUTCDate());
    const dow = weekdays.has(t.getUTCDay());
    if (!(domRestricted && dowRestricted ? dom || dow : dom && dow)) {
      t = new Date(Date.UTC(t.getUTCFullYear(), t.getUTCMonth(), t.getUTCDate() + 1));
      continue;
    }
    if (!hours.has(t.getUTCHours())) {
      t = new Date(t.getTime() + (60 - t.getUTCMinutes()) * 60_000);
      continue;
    }
    if (!minutes.has(t.getUTCMinutes())) {
      t = new Date(t.getTime() + 60_000);
      continue;
    }
    runs.push(t.getTime() / 1000);
    t = new Date(t.getTime() + 60_000);
  }
  return runs;
}
