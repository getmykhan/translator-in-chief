// Storefront pricing. Money is integer cents.
export function volumeDiscountPct(qty: number): number {
  if (qty >= 50) return 15;
  if (qty >= 20) return 10;
  if (qty >= 10) return 5;
  return 0;
}

export interface Quote {
  subtotal: number;
  discount: number;
  total: number;
}

export function quote(unitCents: number, qty: number, coupon: string | null): Quote {
  if (coupon !== null && coupon !== "SAVE5") throw new RangeError("unknown coupon");
  const subtotal = unitCents * qty;
  const discount = Math.round((subtotal * volumeDiscountPct(qty)) / 100) + (coupon === "SAVE5" ? 500 : 0);
  return { subtotal, discount, total: Math.max(subtotal - discount, 0) };
}
