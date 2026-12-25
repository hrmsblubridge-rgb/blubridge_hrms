import { Star } from 'lucide-react';

/** Shared, read-only reward level reference (V1 and V2) for Admin and Employee. */
export const RewardLevelsTable = ({ reference, testId = 'reward-levels-table' }) => {
  if (!reference || !reference.levels?.length) {
    return (
      <p className="px-5 py-6 text-sm text-slate-500 sm:px-6" data-testid="reward-levels-unavailable">
        Reward level information is temporarily unavailable.
      </p>
    );
  }
  const v2 = reference.version === 'V2';
  const withCash = reference.levels.some((l) => l.cash !== undefined);

  return (
    <div data-testid={testId}>
      {reference.explanation && (
        <p className="px-5 pb-4 text-sm text-slate-600 sm:px-6">
          {reference.effective_from ? `Applicable from ${reference.effective_from}. ` : ''}
          {reference.explanation}
        </p>
      )}
      <div className="overflow-x-auto">
        <table className={`w-full text-sm ${v2 ? 'min-w-[820px]' : 'min-w-[420px]'}`}>
          <thead className="border-y border-slate-200 bg-blue-50/60">
            <tr className="text-[11px] uppercase tracking-wide text-slate-600">
              <th className="px-5 py-3 text-left font-semibold sm:px-6">Final stars</th>
              {v2 && <th className="px-3 py-3 text-left font-semibold">Rating</th>}
              <th className="px-3 py-3 text-left font-semibold">Level</th>
              {v2 && (
                <th className="px-3 py-3 text-right font-semibold">
                  Payout<span className="block font-normal normal-case text-slate-400">% of cap</span>
                </th>
              )}
              {v2 && (
                <th className="px-3 py-3 text-right font-semibold">
                  Learning<span className="block font-normal normal-case text-slate-400">70% share</span>
                </th>
              )}
              {v2 && (
                <th className="px-5 py-3 text-right font-semibold sm:px-6">
                  Attendance<span className="block font-normal normal-case text-slate-400">30% share</span>
                </th>
              )}
              {withCash && <th className="px-5 py-3 text-right font-semibold sm:px-6">Cash reward</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {reference.levels.map((l) => (
              <tr key={`${l.stars}-${l.level}`}
                  className={l.highest ? 'bg-amber-50/70' : 'hover:bg-slate-50/70'}
                  data-testid={`reward-level-row-${l.stars.replace(/\s+/g, '-')}`}>
                <td className="px-5 py-3 font-semibold text-slate-800 sm:px-6">{l.stars}</td>
                {v2 && (
                  <td className="px-3 py-3">
                    <span className={`inline-flex h-7 w-7 items-center justify-center rounded-md text-xs font-bold ${
                      l.highest ? 'bg-amber-100 text-amber-800' : 'bg-slate-100 text-slate-600'}`}>
                      {l.rating}
                    </span>
                  </td>
                )}
                <td className={`px-3 py-3 ${l.highest || l.payout === '90.91%'
                  ? 'font-bold text-slate-900' : 'text-slate-700'}`}>
                  <span className="inline-flex items-center gap-2">
                    {l.level}
                    {l.highest && <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />}
                  </span>
                </td>
                {v2 && (
                  <td className="whitespace-nowrap px-3 py-3 text-right tabular-nums">
                    <span className="font-bold text-[#0b5cba]">{l.payout}</span>
                    <span className="ml-2 text-xs text-slate-400">({l.fraction})</span>
                  </td>
                )}
                {v2 && <td className="px-3 py-3 text-right tabular-nums text-slate-700">{l.learning}</td>}
                {v2 && <td className="px-5 py-3 text-right tabular-nums text-slate-700 sm:px-6">{l.attendance}</td>}
                {withCash && (
                  <td className="px-5 py-3 text-right tabular-nums font-semibold text-slate-800 sm:px-6">
                    ₹{Number(l.cash || 0).toLocaleString('en-IN')}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {reference.note && (
        <div className="flex items-start gap-3 border-t border-slate-200 bg-amber-50/50 px-5 py-4 sm:px-6"
             data-testid="reward-levels-note">
          <Star className="mt-0.5 h-4 w-4 shrink-0 fill-amber-400 text-amber-400" />
          <div className="text-sm">
            <p className="font-semibold text-slate-800">{reference.note.title}</p>
            <p className="mt-1 text-slate-600">{reference.note.detail}</p>
          </div>
        </div>
      )}
      <p className="px-5 py-3 text-xs text-slate-500 sm:px-6">
        Negative scores and exceptional cases are handled according to the applicable Star Reward policy.
      </p>
    </div>
  );
};

export const PolicyBadge = ({ version, testId = 'policy-badge' }) => (
  <span data-testid={testId}
        className="inline-flex items-center rounded-full bg-blue-50 px-3 py-1 text-xs font-semibold text-[#0b5cba]">
    Policy {version}
  </span>
);

export const PolicySwitch = ({ versions, value, onChange }) => (
  <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1" data-testid="policy-switch">
    {versions.map((v) => (
      <button key={v} type="button" onClick={() => onChange(v)}
              data-testid={`policy-switch-${v}`}
              className={`rounded-md px-4 py-1.5 text-sm font-semibold transition-colors ${
                value === v ? 'bg-white text-[#0b5cba] shadow-sm' : 'text-slate-500 hover:text-slate-700'}`}>
        {v}
      </button>
    ))}
  </div>
);
