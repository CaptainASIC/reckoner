/**
 * Whether the Orcarouter card should show spendable USD.
 */

export function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

export function showsOrcarouterSpendable(
  providerId: string,
  raw: Record<string, unknown>,
): boolean {
  if (providerId !== 'orcarouter') return false;
  const spendable = raw.spendable_usd;
  const wallet = raw.wallet_usd;
  if (!isFiniteNumber(spendable) || !isFiniteNumber(wallet)) return false;
  if (spendable < wallet) return true;
  return spendable === 0 && wallet < 0;
}
