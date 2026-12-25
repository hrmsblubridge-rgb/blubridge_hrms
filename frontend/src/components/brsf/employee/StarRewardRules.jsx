import { useState } from 'react';
import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';

const RuleTable = ({ title, tone, rows, note, testId }) => (
  <div data-testid={testId}>
    <div className={`px-5 py-3 sm:px-6 ${tone === 'positive' ? 'bg-emerald-50/70' : 'bg-rose-50/70'}`}>
      <h4 className={`text-sm font-bold ${tone === 'positive' ? 'text-emerald-800' : 'text-rose-800'}`}>
        {title}
      </h4>
    </div>
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] text-sm">
        <thead className="border-y border-slate-200 bg-slate-50/70">
          <tr className="text-[11px] uppercase tracking-wide text-slate-500">
            <th className="px-5 py-2.5 text-left font-semibold sm:px-6">Rule</th>
            <th className="px-3 py-2.5 text-left font-semibold">Star count</th>
            <th className="px-5 py-2.5 text-left font-semibold sm:px-6">Period</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((r, i) => (
            <tr key={`${r.rule}-${i}`}>
              <td className="px-5 py-3 text-slate-700 sm:px-6">{r.rule}</td>
              <td className={`px-3 py-3 font-semibold tabular-nums ${
                tone === 'positive' ? 'text-emerald-700' : 'text-rose-700'}`}>{r.stars}</td>
              <td className="px-5 py-3 text-slate-600 sm:px-6">{r.period}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    {note && <p className="px-5 py-3 text-xs text-slate-500 sm:px-6">{note}</p>}
  </div>
);

/** Version-aware policy reference — separate from the employee's own results. */
export const StarRewardRules = ({ rules, monthLabel, policyHref }) => {
  const [open, setOpen] = useState(false);
  if (!rules) return null;

  return (
    <div className="rounded-xl border border-slate-200 bg-white" data-testid="star-reward-rules">
      <div className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6">
        <button type="button" onClick={() => setOpen((s) => !s)}
                data-testid="toggle-star-reward-rules"
                className="inline-flex items-center gap-2 text-sm font-semibold text-[#0b5cba] hover:underline">
          {open ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
          {open ? 'Hide Star Reward Rules' : 'View Star Reward Rules'}
        </button>
        <a href={policyHref} target="_blank" rel="noreferrer" data-testid="policy-link"
           className="inline-flex items-center gap-1 text-sm font-semibold text-[#0b5cba] hover:underline">
          View {monthLabel?.split(' ')[0]} policy <ExternalLink className="h-3.5 w-3.5" />
        </a>
      </div>

      {open && (
        <div className="border-t border-slate-200" data-testid="star-reward-rules-body">
          <p className="px-5 py-4 text-sm text-slate-600 sm:px-6">
            These tables show how stars are earned and deducted under Policy {rules.version}.
          </p>
          <RuleTable title="Positive Star Rules" tone="positive" rows={rules.positive}
                     note={rules.positive_note} testId="positive-star-rules" />
          <RuleTable title="Negative Star Rules" tone="negative" rows={rules.negative}
                     note={rules.negative_note} testId="negative-star-rules" />
        </div>
      )}
    </div>
  );
};
