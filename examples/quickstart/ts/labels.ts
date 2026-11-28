// Parcel labels for the warehouse printer.

export function formatKg(grams: number): string {
  return `${(grams / 1000).toFixed(1)} kg`;
}

export function labelLine(name: string, grams: number): string {
  const clean = name.trim().replace(/\s+/g, ' ').toUpperCase();
  return `${clean.slice(0, 24).padEnd(24, '.')} ${formatKg(grams).padStart(9)}`;
}
