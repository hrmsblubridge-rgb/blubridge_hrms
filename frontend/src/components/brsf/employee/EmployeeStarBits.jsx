import { ChevronDown } from 'lucide-react';

/** Month dropdown built from the backend's authorized month list (labels only). */
export const MonthSelect = ({ value, months, onChange, testId, disabled }) => (
  <div className="relative">
    <select
      value={value || ''}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
      data-testid={testId}
      className="appearance-none w-full sm:w-52 rounded-lg border border-slate-300 bg-white px-4 py-2.5
                 pr-10 text-sm font-semibold text-slate-800 shadow-sm transition-colors
                 hover:border-slate-400 focus:border-[#0b5cba] focus:outline-none focus:ring-2
                 focus:ring-[#0b5cba]/20 disabled:bg-slate-100 disabled:text-slate-400"
    >
      {(months || []).map((m) => (
        <option key={m.month} value={m.month}>{m.label}</option>
      ))}
    </select>
    <ChevronDown className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4 text-slate-400" />
  </div>
);

export const StatusBadge = ({ status, testId }) => {
  const map = {
    finalized: ['Finalized', 'bg-emerald-100 text-emerald-800'],
    awaiting_hr: ['Awaiting HR', 'bg-amber-100 text-amber-800'],
    not_generated: ['Not Generated', 'bg-slate-100 text-slate-600'],
    ineligible: ['Ineligible', 'bg-slate-100 text-slate-600'],
  };
  const [label, cls] = map[status] || map.not_generated;
  return (
    <span data-testid={testId} className={`inline-flex items-center rounded-full px-3 py-1 text-xs font-semibold ${cls}`}>
      {label}
    </span>
  );
};

/** Whole-number star value with the approved colour treatment. */
export const StarValue = ({ value, testId }) => {
  if (value === null || value === undefined) {
    return <span data-testid={testId} className="text-sm text-slate-400">Not available</span>;
  }
  const n = Math.round(Number(value));
  const cls = n > 0 ? 'bg-emerald-50 text-emerald-700'
    : n < 0 ? 'bg-rose-50 text-rose-700' : 'bg-slate-100 text-slate-500';
  return (
    <span data-testid={testId}
          className={`inline-flex min-w-[48px] justify-center rounded-md px-2.5 py-1 text-sm font-bold tabular-nums ${cls}`}>
      {n > 0 ? `+${n}` : n < 0 ? `\u2212${Math.abs(n)}` : '0'}
    </span>
  );
};

export const signed = (value) => {
  if (value === null || value === undefined) return '—';
  const n = Math.round(Number(value));
  return n > 0 ? `+${n}` : n < 0 ? `\u2212${Math.abs(n)}` : '0';
};
