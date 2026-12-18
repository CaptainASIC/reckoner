/**
 * Orcarouter note: spendable USD when it is below the wallet,
 * or when spendable is 0 and the wallet is negative.
 */

import { formatUSD } from '../utils/format';

import { isFiniteNumber } from '../utils/orcarouterDisplay';

export function OrcarouterSpendable({ raw }: { raw: Record<string, unknown> }) {
  const spendable = raw.spendable_usd;
  if (!isFiniteNumber(spendable)) return null;
  return (
    <p className="text-xs text-gray-500">
      Spendable now {formatUSD(spendable)}
    </p>
  );
}
