/**
 * Civitai card body: civitai.com and civitai.red shown separately.
 */

import { formatBuzz } from '../utils/format';
import { civitaiSiteViews, type CivitaiSiteView } from '../utils/civitaiDisplay';

function ColorFigure({
  label,
  value,
  className,
  large,
}: {
  label: string;
  value: number;
  className: string;
  large?: boolean;
}) {
  return (
    <div>
      <p className="text-xs text-gray-500 uppercase tracking-wide mb-0.5">{label}</p>
      <p className={`${large ? 'text-2xl' : 'text-lg'} font-bold tabular-nums ${className}`}>
        {formatBuzz(value)}
      </p>
    </div>
  );
}

function SiteColors({ view }: { view: Extract<CivitaiSiteView, { kind: 'colors' }> }) {
  const yellow = view.yellow;
  // Blue and green are already finite or null. Yellow is null only when a site omitted it.
  // A legacy NaN or Infinity yellow stays in the total, as before.
  const total = (yellow ?? 0) + (view.blue ?? 0) + (view.green ?? 0);
  return (
    <div className="space-y-3">
      {yellow !== null && (
        <ColorFigure label="Yellow Buzz" value={yellow} className="text-amber-400" large />
      )}
      <div className="grid grid-cols-2 gap-3">
        {view.blue !== null && (
          <ColorFigure label="Blue Buzz" value={view.blue} className="text-blue-400" />
        )}
        {view.green !== null && (
          <ColorFigure label="Green Buzz" value={view.green} className="text-emerald-400" />
        )}
      </div>
      <div className="flex justify-between text-xs text-gray-500 border-t border-gray-800/60 pt-2">
        <span>Total</span>
        <span className="tabular-nums font-semibold text-gray-300">{formatBuzz(total)}</span>
      </div>
    </div>
  );
}

function SiteBlock({ view }: { view: CivitaiSiteView }) {
  return (
    <div className="space-y-2">
      <p className="text-xs text-gray-400 uppercase tracking-wide">{view.site}</p>
      {view.kind === 'colors' && <SiteColors view={view} />}
      {view.kind === 'accounts' && (
        <p className="text-2xl font-bold tabular-nums text-amber-400">{formatBuzz(view.total)}</p>
      )}
      {view.kind === 'unavailable' && (
        <p className="text-sm text-gray-500">Unavailable: {view.reason}</p>
      )}
    </div>
  );
}

export function CivitaiBreakdown({ raw }: { raw: Record<string, unknown> }) {
  const views = civitaiSiteViews(raw);
  return (
    <div className="space-y-4">
      {views.map((view) => (
        <SiteBlock key={view.site} view={view} />
      ))}
    </div>
  );
}
