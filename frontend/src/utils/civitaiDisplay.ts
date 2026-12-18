/**
 * Decide whether a Civitai snapshot uses the Civitai card layout,
 * and turn raw_data into one view per site.
 *
 * When raw_data.sites is an object, only sites is read.
 */

import { isFiniteNumber } from './finiteNumber';

export type CivitaiSiteView =
  | {
      kind: 'colors';
      site: string;
      yellow: number | null;
      blue: number | null;
      green: number | null;
    }
  | {
      kind: 'accounts';
      site: string;
      total: number;
    }
  | {
      kind: 'unavailable';
      site: string;
      reason: string;
    };

// Same site ids, in the same order, as CIVITAI_SITES in
// backend/providers/civitai.py.
const SITE_KEYS = ['civitai.com', 'civitai.red'] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/** Civitai layout when sites is an object, top-level yellow is a number, or accounts is a list. */
export function usesCivitaiLayout(providerId: string, raw: Record<string, unknown>): boolean {
  if (providerId !== 'civitai') return false;
  if (isRecord(raw.sites)) return true;
  if (typeof raw.yellow === 'number') return true;
  return Array.isArray(raw.accounts);
}

function sumAccountBalances(accounts: unknown[]): number | null {
  let total = 0;
  let sawBalance = false;
  for (const account of accounts) {
    if (!isRecord(account) || !isFiniteNumber(account.balance)) continue;
    total += account.balance;
    sawBalance = true;
  }
  return sawBalance ? total : null;
}

function unavailable(site: string, reason: string): CivitaiSiteView {
  return { kind: 'unavailable', site, reason };
}

function viewFromColors(site: string, source: Record<string, unknown>): CivitaiSiteView {
  return {
    kind: 'colors',
    site,
    // Legacy snapshots reach here only when top-level yellow is a number,
    // including NaN or Infinity.
    yellow: typeof source.yellow === 'number' ? source.yellow : null,
    blue: isFiniteNumber(source.blue) ? source.blue : null,
    green: isFiniteNumber(source.green) ? source.green : null,
  };
}

function viewFromSiteColors(site: string, source: Record<string, unknown>): CivitaiSiteView {
  return {
    kind: 'colors',
    site,
    yellow: isFiniteNumber(source.yellow) ? source.yellow : null,
    blue: isFiniteNumber(source.blue) ? source.blue : null,
    green: isFiniteNumber(source.green) ? source.green : null,
  };
}

function hasFiniteColor(source: Record<string, unknown>): boolean {
  return (
    isFiniteNumber(source.yellow) ||
    isFiniteNumber(source.blue) ||
    isFiniteNumber(source.green)
  );
}

function viewFromAccounts(site: string, accounts: unknown[]): CivitaiSiteView {
  const total = sumAccountBalances(accounts);
  if (total === null) return unavailable(site, 'unexpected response');
  return { kind: 'accounts', site, total };
}

function viewFromSite(site: string, value: unknown): CivitaiSiteView {
  if (!isRecord(value)) return unavailable(site, 'not reported');
  if (value.status === 'unavailable') {
    const reason = typeof value.reason === 'string' && value.reason.length > 0
      ? value.reason
      : 'not reported';
    return unavailable(site, reason);
  }
  if (value.status !== 'ok') return unavailable(site, 'not reported');
  if (hasFiniteColor(value)) return viewFromSiteColors(site, value);
  if (Array.isArray(value.accounts)) return viewFromAccounts(site, value.accounts);
  return unavailable(site, 'unexpected response');
}

function legacyCivitaiView(raw: Record<string, unknown>): CivitaiSiteView {
  if (typeof raw.yellow === 'number') return viewFromColors('civitai.com', raw);
  if (Array.isArray(raw.accounts)) return viewFromAccounts('civitai.com', raw.accounts);
  return unavailable('civitai.com', 'unexpected response');
}

/** One view per site. Sites are never added together. */
export function civitaiSiteViews(raw: Record<string, unknown>): CivitaiSiteView[] {
  if (!isRecord(raw.sites)) return [legacyCivitaiView(raw)];
  const sites = raw.sites;
  return SITE_KEYS.map((site) => {
    if (!(site in sites)) return unavailable(site, 'not reported');
    return viewFromSite(site, sites[site]);
  });
}
