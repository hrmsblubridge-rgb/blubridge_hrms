import { ArrowRight, Clock, Info, Star } from 'lucide-react';
import { MonthSelect, StatusBadge, signed } from './EmployeeStarBits';

const Metric = ({ label, value, tone, testId }) => (
  <div data-testid={testId}
       className={`px-6 py-5 ${tone === 'total' ? 'rounded-xl bg-[#0b5cba] text-white' : ''}`}>
    <div className="flex items-start justify-between gap-2">
      <p className={`text-sm ${tone === 'total' ? 'text-white/80' : 'text-slate-500'}`}>{label}</p>
      {tone === 'total' && <Star className="h-5 w-5 shrink-0 fill-yellow-300 text-yellow-300" />}
    </div>
    <p className={`mt-2 text-3xl font-bold tabular-nums ${
      tone === 'total' ? 'text-white'
        : tone === 'positive' ? 'text-emerald-700'
        : tone === 'negative' ? 'text-rose-700' : 'text-slate-900'}`}>
      {value}
    </p>
  </div>
);

export const MonthComparison = ({ months, from, to, onFrom, onTo, onCompare, data, error,
                                  loading, available, onViewMonth }) => {
  if (!available) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white px-6 py-16 text-center"
           data-testid="comparison-unavailable">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-slate-100">
          <Info className="h-5 w-5 text-slate-400" />
        </div>
        <p className="mt-4 text-sm text-slate-600">
          Month comparison will be available once you have at least two eligible completed months.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-6" data-testid="month-comparison">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
        <div>
          <h2 className="text-2xl font-bold text-slate-900 sm:text-3xl" data-testid="comparison-heading">
            {data?.range_label || 'Select a period'}
          </h2>
          <p className="mt-1 text-sm text-slate-500" data-testid="comparison-subheading">
            {data ? `${data.selected_months} completed month${data.selected_months === 1 ? '' : 's'} selected`
                  : 'Choose a start and end month, then compare.'}
          </p>
        </div>
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <p className="mb-1 text-sm text-slate-500">From month</p>
            <MonthSelect value={from} months={months} onChange={onFrom} testId="comparison-from" />
          </div>
          <div>
            <p className="mb-1 text-sm text-slate-500">To month</p>
            <MonthSelect value={to} months={months} onChange={onTo} testId="comparison-to" />
          </div>
          <button type="button" onClick={onCompare} disabled={loading}
                  data-testid="comparison-compare-btn"
                  className="rounded-lg bg-[#0b5cba] px-6 py-2.5 text-sm font-semibold text-white shadow-sm
                             transition-colors hover:bg-[#094a96] disabled:opacity-60">
            Compare
          </button>
        </div>
      </div>

      {error && (
        <p className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
           data-testid="comparison-error">{error}</p>
      )}

      {data && (
        <>
          <div className="grid grid-cols-1 gap-4 rounded-xl border border-slate-200 bg-white p-1 sm:grid-cols-2 lg:grid-cols-4 lg:divide-x lg:divide-slate-200">
            <Metric label="Finalized months" testId="comparison-finalized-months"
                    value={`${data.finalized_months} of ${data.selected_months}`} />
            <Metric label="Positive stars" tone="positive" testId="comparison-positive"
                    value={data.total_positive === null ? 'Not available' : signed(data.total_positive)} />
            <Metric label="Negative stars" tone="negative" testId="comparison-negative"
                    value={data.total_negative === null ? 'Not available' : signed(data.total_negative)} />
            <Metric label="Total stars" tone="total" testId="comparison-total"
                    value={data.total_stars === null ? 'Not available' : data.total_stars} />
          </div>

          {data.included_months === 0 && (
            <p className="rounded-lg border border-slate-200 bg-slate-50 px-5 py-4 text-sm text-slate-700"
               data-testid="comparison-no-results">
              Star Rewards have not been generated for the selected period.
            </p>
          )}

          {data.provisional_months?.length > 0 && (
            <div className="flex items-start gap-3 rounded-lg border border-amber-200 bg-amber-50 px-5 py-4"
                 data-testid="comparison-provisional-banner">
              <Clock className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" />
              <div className="text-sm text-amber-800">
                <p className="font-semibold text-amber-900">
                  {data.finalized_months === 0
                    ? 'Provisional Star Rewards'
                    : 'Finalized and provisional Star Rewards'}
                </p>
                <p className="mt-1">
                  {data.finalized_months === 0
                    ? 'The displayed totals are based on currently available Star Rewards. These results are awaiting HR finalization and may change after review.'
                    : 'The displayed totals include both finalized and provisional Star Rewards. Results awaiting HR finalization may change after review.'}
                  {data.not_generated_months > 0 && (
                    <> {' '}Totals include the {data.included_months} available monthly result
                      {data.included_months === 1 ? '' : 's'}; {data.not_generated_months} selected month
                      {data.not_generated_months === 1 ? ' has' : 's have'} not been generated.</>
                  )}
                </p>
              </div>
            </div>
          )}

          {data.provisional_months?.length === 0 && data.not_generated_months > 0
            && data.included_months > 0 && (
            <p className="rounded-lg border border-slate-200 bg-slate-50 px-5 py-4 text-sm text-slate-700"
               data-testid="comparison-coverage-note">
              Totals include the {data.included_months} available monthly result
              {data.included_months === 1 ? '' : 's'}. {data.not_generated_months} selected month
              {data.not_generated_months === 1 ? ' has' : 's have'} not been generated.
            </p>
          )}

          {data.policy_subtotals?.length > 1 && (
            <div className="rounded-xl border border-slate-200 bg-white px-5 py-4" data-testid="policy-subtotals">
              <p className="text-sm font-semibold text-slate-800">Policy subtotals</p>
              <p className="mt-0.5 text-xs text-slate-500">Each month keeps its original scoring rules.</p>
              <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                {data.policy_subtotals.map((s) => (
                  <div key={s.version} className="rounded-lg bg-slate-50 px-4 py-3 text-sm"
                       data-testid={`policy-subtotal-${s.version}`}>
                    <span className="font-semibold text-slate-800">Policy {s.version}</span>
                    <span className="text-slate-500"> · {s.months} month{s.months === 1 ? '' : 's'}</span>
                    <div className="mt-1 text-slate-600">
                      Positive {signed(s.positive)} · Negative {signed(s.negative)} ·{' '}
                      <span className="font-semibold text-slate-800">Total {s.total}</span>
                    </div>
                  </div>
                ))}
              </div>
              <p className="mt-3 text-xs text-slate-500">
                V1 and V2 use different criteria and monthly maximums. The combined figure above is the
                historical total of the available monthly scores.
              </p>
            </div>
          )}

          <div className="rounded-xl border border-slate-200 bg-white" data-testid="comparison-table">
            <h3 className="px-5 py-5 text-lg font-bold text-slate-900 sm:px-6">Monthly results</h3>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[860px] text-sm">
                <thead className="border-y border-slate-200 bg-slate-50/70">
                  <tr className="text-[11px] uppercase tracking-wide text-slate-500">
                    <th className="px-5 py-3 text-left font-semibold sm:px-6">Month</th>
                    <th className="px-3 py-3 text-left font-semibold">Status</th>
                    <th className="px-3 py-3 text-left font-semibold">Positive</th>
                    <th className="px-3 py-3 text-left font-semibold">Negative</th>
                    <th className="px-3 py-3 text-left font-semibold">Total</th>
                    <th className="px-3 py-3 text-left font-semibold">Recognition</th>
                    <th className="px-3 py-3 text-left font-semibold">Award level</th>
                    <th className="px-5 py-3 text-left font-semibold sm:px-6">Details</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.rows.map((r) => (
                    <tr key={r.month} className="hover:bg-slate-50/70" data-testid={`comparison-row-${r.month}`}>
                      <td className="px-5 py-4 sm:px-6">
                        <div className="font-semibold text-slate-800">{r.month_label}</div>
                        <div className="text-xs text-slate-400">Policy {r.version}</div>
                      </td>
                      <td className="px-3 py-4"><StatusBadge status={r.status} testId={`comparison-status-${r.month}`} /></td>
                      <td className="px-3 py-4 font-semibold text-emerald-700 tabular-nums">
                        {r.generated ? signed(r.positive) : '—'}
                      </td>
                      <td className="px-3 py-4 font-semibold text-rose-700 tabular-nums">
                        {r.generated ? signed(r.negative) : '—'}
                      </td>
                      <td className="px-3 py-4 text-base font-bold text-[#0b5cba] tabular-nums">
                        {r.generated ? r.total : '—'}
                      </td>
                      <td className="px-3 py-4 text-slate-700 tabular-nums">
                        {r.generated ? (r.recognition ?? 'Not available') : '—'}
                      </td>
                      <td className="px-3 py-4 text-slate-700">
                        {r.generated ? (r.award_level || 'Not available') : '—'}
                        {r.generated && r.provisional && (
                          <span className="block text-xs text-amber-700">Provisional</span>
                        )}
                      </td>
                      <td className="px-5 py-4 sm:px-6">
                        <button type="button" onClick={() => onViewMonth(r.month)}
                                data-testid={`comparison-view-${r.month}`}
                                className="inline-flex items-center gap-1 text-sm font-semibold text-[#0b5cba] hover:underline">
                          View month <ArrowRight className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
};
