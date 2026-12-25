import { useEffect, useMemo, useState } from 'react';
import { ChevronRight, Clock, Info, Star } from 'lucide-react';
import { MonthSelect, StatusBadge, StarValue, signed } from './EmployeeStarBits';
import { CriterionDetail } from './CriterionDetail';
import { StarRewardRules } from './StarRewardRules';

const FILTERS = [
  ['all', 'All rules'],
  ['positive', 'Positive'],
  ['negative', 'Negative'],
];

const SummaryCard = ({ label, value, tone, testId }) => (
  <div data-testid={testId}
       className={`rounded-xl border p-5 shadow-sm transition-shadow hover:shadow-md ${
         tone === 'total' ? 'border-[#0b5cba] bg-[#0b5cba] text-white' : 'border-slate-200 bg-white'}`}>
    <div className="flex items-start justify-between gap-2">
      <p className={`text-sm ${tone === 'total' ? 'text-white/80' : 'text-slate-500'}`}>{label}</p>
      {tone === 'total' && <Star className="w-5 h-5 fill-yellow-300 text-yellow-300 shrink-0" />}
    </div>
    <p className={`mt-3 font-bold tabular-nums ${
      tone === 'total' ? 'text-4xl text-white'
        : tone === 'positive' ? 'text-4xl text-emerald-700'
        : tone === 'negative' ? 'text-4xl text-rose-700'
        : tone === 'text' ? 'text-xl leading-snug text-slate-900'
        : typeof value === 'string' ? 'text-xl leading-snug text-slate-900'
        : 'text-4xl text-slate-900'}`}>
      {value}
    </p>
  </div>
);

const EmptyState = ({ title, message, testId }) => (
  <div className="rounded-xl border border-slate-200 bg-white px-6 py-16 text-center" data-testid={testId}>
    <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-slate-100">
      <Info className="h-5 w-5 text-slate-400" />
    </div>
    <h3 className="mt-4 text-base font-semibold text-slate-800">{title}</h3>
    <p className="mx-auto mt-2 max-w-md text-sm text-slate-500">{message}</p>
  </div>
);

const GroupHeader = ({ tone, label }) => (
  <tr className={tone === 'positive' ? 'bg-emerald-50/70' : 'bg-rose-50/70'}>
    <td colSpan={4} className={`px-5 py-2.5 text-sm font-bold sm:px-6 ${
      tone === 'positive' ? 'text-emerald-800' : 'text-rose-800'}`}>
      {label}
    </td>
  </tr>
);

const SubtotalRow = ({ label, value, tone, testId }) => (
  <tr className="border-t border-slate-200 bg-slate-50/60">
    <td className="px-5 py-3 text-sm font-bold text-slate-800 sm:px-6">{label}</td>
    <td colSpan={2} />
    <td className={`sticky right-0 bg-slate-50/95 px-5 py-3 text-right text-base font-bold tabular-nums sm:static sm:bg-transparent sm:px-6 ${
      tone === 'positive' ? 'text-emerald-700' : 'text-rose-700'}`} data-testid={testId}>
      {signed(value)}
    </td>
  </tr>
);

export const MonthlyView = ({ data, months, month, onMonthChange, loading }) => {
  const [filter, setFilter] = useState('all');
  const [open, setOpen] = useState({});

  useEffect(() => {
    setOpen({});
    setFilter('all');
  }, [month]);

  const rows = data?.rows || [];
  const positiveRows = useMemo(() => rows.filter((r) => r.group === 'positive'), [rows]);
  const negativeRows = useMemo(() => rows.filter((r) => r.group === 'negative'), [rows]);
  const showPositive = filter !== 'negative';
  const showNegative = filter !== 'positive';

  const header = (
    <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 className="text-2xl font-bold text-slate-900 sm:text-3xl" data-testid="monthly-heading">
          {data?.month_label || '—'}
        </h2>
        {data?.weeks ? (
          <span className="text-base text-slate-500">{data.weeks} review weeks ·</span>
        ) : null}
        {data?.version && <span className="text-base text-slate-500">Policy {data.version}</span>}
        {data && <StatusBadge status={data.status} testId="monthly-status-badge" />}
      </div>
      <div className="flex items-center gap-3">
        <span className="hidden text-sm text-slate-500 sm:inline">Reward month</span>
        <MonthSelect value={month} months={months} onChange={onMonthChange} testId="monthly-month-select" />
      </div>
    </div>
  );

  if (loading) {
    return (
      <div className="space-y-6" data-testid="monthly-loading">
        {header}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="h-32 animate-pulse rounded-xl border border-slate-200 bg-slate-100" />
          ))}
        </div>
      </div>
    );
  }

  const renderRow = (r) => {
    const isOpen = !!open[r.code];
    return [
      <tr key={r.code} className={`${isOpen ? 'bg-blue-50/50' : 'hover:bg-slate-50/70'} transition-colors`}>
        <td className="px-5 py-4 sm:px-6">
          <button type="button" disabled={!r.detail}
                  onClick={() => setOpen((s) => ({ ...s, [r.code]: !s[r.code] }))}
                  data-testid={`breakdown-toggle-${r.code}`}
                  className="flex items-center gap-2 text-left disabled:cursor-default">
            {r.detail ? (
              <ChevronRight className={`h-4 w-4 shrink-0 text-[#0b5cba] transition-transform ${isOpen ? 'rotate-90' : ''}`} />
            ) : <span className="w-4 shrink-0" />}
            <span className={`font-semibold ${isOpen ? 'text-[#0b5cba]' : 'text-slate-800'}`}>
              {r.category}
            </span>
          </button>
        </td>
        <td className="px-3 py-4 text-slate-600">{r.rule}</td>
        <td className="px-3 py-4 text-slate-600">{r.reason}</td>
        <td className={`sticky right-0 px-5 py-4 text-right sm:static sm:px-6 ${
          isOpen ? 'bg-blue-50/90' : 'bg-white'} sm:bg-transparent`}>
          <StarValue value={r.stars} testId={`breakdown-stars-${r.code}`} />
        </td>
      </tr>,
      isOpen && r.detail ? (
        <tr key={`${r.code}-detail`} className="bg-blue-50/30">
          <td colSpan={4} className="p-0">
            <CriterionDetail detail={r.detail} code={r.code} />
          </td>
        </tr>
      ) : null,
    ];
  };

  const showResults = data?.generated;

  return (
    <div className="space-y-6" data-testid="monthly-view">
      {header}

      {data?.status === 'awaiting_hr' && (
        <div className="flex items-start gap-3 rounded-xl border border-amber-200 bg-amber-50 px-5 py-4"
             data-testid="provisional-banner">
          <Clock className="mt-0.5 h-5 w-5 shrink-0 text-amber-600" />
          <div>
            <p className="text-sm font-semibold text-amber-900">Star Rewards Awaiting HR Finalization</p>
            <p className="mt-1 text-sm text-amber-800">
              The HR team has not yet finalized your Star Rewards for {data.month_label}. The stars,
              recognition and award level displayed below are provisional and may change until finalization.
            </p>
          </div>
        </div>
      )}

      {data?.status === 'not_generated' && (
        <EmptyState title="Star Rewards Not Generated" message={data.message} testId="not-generated-state" />
      )}
      {data?.status === 'ineligible' && (
        <EmptyState title="Not eligible for this month" message={data.message} testId="ineligible-state" />
      )}

      {showResults && (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <SummaryCard label="Positive stars" tone="positive" testId="card-positive"
                         value={signed(data.positive)} />
            <SummaryCard label="Negative stars" tone="negative" testId="card-negative"
                         value={signed(data.negative)} />
            <SummaryCard label="Total stars" tone="total" testId="card-total"
                         value={data.total ?? '—'} />
            <SummaryCard label="Recognition" testId="card-recognition"
                         value={data.recognition ?? 'Not available'} />
            <SummaryCard label={data.provisional ? 'Award level · Provisional' : 'Award level'}
                         tone="text" testId="card-award-level"
                         value={data.award_level || 'Not available'} />
          </div>

          {data.awards?.length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-white px-5 py-4" data-testid="approved-awards">
              <p className="text-sm font-semibold text-slate-800">Approved recognition award</p>
              <p className="mt-1 text-sm text-slate-600">{data.awards.map((a) => a.title).join(' · ')}</p>
            </div>
          )}

          <div className="rounded-xl border border-slate-200 bg-white" data-testid="star-breakdown">
            <div className="flex flex-col gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between sm:px-6">
              <h3 className="text-lg font-bold text-slate-900">Star breakdown</h3>
              <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1">
                {FILTERS.map(([key, label]) => (
                  <button key={key} type="button" onClick={() => setFilter(key)}
                          data-testid={`breakdown-filter-${key}`}
                          className={`rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
                            filter === key ? 'bg-white text-[#0b5cba] shadow-sm' : 'text-slate-500 hover:text-slate-700'}`}>
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] text-sm">
                <thead className="border-y border-slate-200 bg-slate-50/70">
                  <tr className="text-[11px] uppercase tracking-wide text-slate-500">
                    <th className="px-5 py-3 text-left font-semibold sm:px-6">Category</th>
                    <th className="px-3 py-3 text-left font-semibold">Policy rule</th>
                    <th className="px-3 py-3 text-left font-semibold">Why you earned or lost stars</th>
                    <th className="sticky right-0 bg-slate-50/95 px-5 py-3 text-right font-semibold sm:static sm:bg-transparent sm:px-6">
                      Stars
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {showPositive && <GroupHeader tone="positive" label="Positive stars" />}
                  {showPositive && positiveRows.map(renderRow)}
                  {showPositive && (
                    <SubtotalRow label="Total positive stars" value={data.positive}
                                 tone="positive" testId="subtotal-positive" />
                  )}
                  {showNegative && <GroupHeader tone="negative" label="Negative stars" />}
                  {showNegative && negativeRows.map(renderRow)}
                  {showNegative && (
                    <SubtotalRow label="Total negative stars" value={data.negative}
                                 tone="negative" testId="subtotal-negative" />
                  )}
                  {filter === 'all' && (
                    <tr className="border-t-2 border-[#0b5cba]/20 bg-blue-50/60">
                      <td className="px-5 py-4 text-base font-bold text-[#0b5cba] sm:px-6">Final stars</td>
                      <td colSpan={2} className="px-3 py-4 text-sm text-slate-600">
                        {`${signed(data.positive)} earned \u2013 ${Math.abs(data.negative || 0)} deducted`}
                      </td>
                      <td className="sticky right-0 bg-blue-50/95 px-5 py-4 text-right text-xl font-bold tabular-nums text-[#0b5cba] sm:static sm:bg-transparent sm:px-6"
                          data-testid="final-stars">
                        {data.total}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          <StarRewardRules rules={data.rules} monthLabel={data.month_label}
                           policyHref="/employee/policies" />

          {data.review_pending && (
            <p className="text-sm text-slate-500" data-testid="review-note">
              Some criteria for this month are still under review by HR.
            </p>
          )}
        </>
      )}
    </div>
  );
};
