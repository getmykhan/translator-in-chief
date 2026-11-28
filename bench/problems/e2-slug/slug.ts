// URL slugs for article titles.

export function slugify(title: string, maxLength: number): string {
  const slug = title
    .toLowerCase()
    .replace(/['’]/g, '') // don't -> dont
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return slug.slice(0, maxLength).replace(/-+$/, '');
}

export function uniqueSlug(title: string, taken: string[], maxLength: number): string {
  const base = slugify(title, maxLength) || 'untitled';
  if (!taken.includes(base)) return base;
  for (let n = 2; ; n++) {
    const suffix = `-${n}`;
    const candidate = base.slice(0, Math.max(0, maxLength - suffix.length)) + suffix;
    if (!taken.includes(candidate)) return candidate;
  }
}
