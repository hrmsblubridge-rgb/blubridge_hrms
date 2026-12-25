/** Read-only supporting detail for one employee star criterion. */
const Head = ({ cols }) => (
  <thead>
    <tr className="text-[11px] uppercase tracking-wide text-slate-500">
      {cols.map((c) => (
        <th key={c} className="px-3 py-2 text-left font-semibold whitespace-nowrap">{c}</th>
      ))}
    </tr>
  </thead>
);

const Shell = ({ children, note }) => (
  <div className="px-4 sm:px-6 pb-5">
    <div className="overflow-x-auto">
      <table className="w-full min-w-[620px] text-sm">{children}</table>
    </div>
    {note && <p className="mt-3 text-sm text-slate-600">{note}</p>}
  </div>
);

const hhmm = (v) => {
  if (!v || typeof v !== 'string' || !v.includes(':')) return v || '—';
  const [h, m] = v.split(':');
  return `${Number(h)}h ${m}m`;
};

const Stars = ({ v }) => {
  const n = Math.round(Number(v || 0));
  return (
    <span className={`font-semibold tabular-nums ${n > 0 ? 'text-emerald-700' : n < 0 ? 'text-rose-700' : 'text-slate-500'}`}>
      {n > 0 ? `+${n}` : n < 0 ? `\u2212${Math.abs(n)}` : '0'}
    </span>
  );
};

export const CriterionDetail = ({ detail, code }) => {
  if (!detail) return null;

  if (detail.type === 'monthly') {
    return (
      <div className="px-4 sm:px-6 pb-5 text-sm text-slate-700" data-testid={`detail-${code}`}>
        <p>Monthly maximum: <span className="font-semibold">{detail.maximum} star(s)</span></p>
        <p className="mt-1">
          Applied to this month: <span className="font-semibold">{detail.stars} star(s)</span>
        </p>
        <p className="mt-1 text-slate-600">{detail.assessment}</p>
      </div>
    );
  }

  if (detail.type === 'attendance') {
    return (
      <div className="px-4 sm:px-6 pb-5 text-sm text-slate-700" data-testid={`detail-${code}`}>
        <p className="mb-2">
          Assessment period: <span className="font-semibold">{detail.period}</span>
        </p>
        {detail.breaches?.length === 0 && (
          <p className="text-slate-600">No leave or absence was recorded in this period.</p>
        )}
        {detail.breaches?.length > 0 && (
          <ul className="space-y-1">
            {detail.breaches.map((b) => (
              <li key={b.date} className="text-slate-600">
                {b.date} — {b.kind} recorded during the eligible period
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }

  if (detail.type === 'weekly' || detail.type === 'weekly_shortfall') {
    const shortfall = detail.type === 'weekly_shortfall';
    return (
      <Shell
        note={shortfall
          ? `The required weekly research average is ${hhmm(detail.minimum_hhmm)}.`
          : (detail.raw_total !== detail.monthly_contribution
            ? `${detail.raw_total} weekly stars → ${detail.monthly_contribution} monthly stars. Your monthly contribution includes the applicable policy normalization.`
            : `${detail.monthly_contribution} monthly stars from the weekly assessment.`)}
      >
        <Head cols={shortfall
          ? ['Week', 'Dates', 'Eligible days', 'Daily average', 'Weekly stars']
          : ['Week', 'Dates', 'Weekly stars']} />
        <tbody className="divide-y divide-slate-100" data-testid={`detail-${code}`}>
          {detail.rows.map((r) => (
            <tr key={r.week}>
              <td className="px-3 py-2 text-slate-700">Week {r.week}</td>
              <td className="px-3 py-2 text-slate-600 whitespace-pre-line">{r.label || r.dates}</td>
              {shortfall && <td className="px-3 py-2 text-slate-600">{r.eligible_days}</td>}
              {shortfall && <td className="px-3 py-2 text-slate-600">{hhmm(r.average_hhmm)}</td>}
              <td className="px-3 py-2"><Stars v={r.stars} /></td>
            </tr>
          ))}
        </tbody>
      </Shell>
    );
  }

  if (detail.type === 'research') {
    return (
      <Shell note={detail.evidence
        ? `${detail.raw_total} weekly stars → ${detail.monthly_contribution} monthly stars. The V2 research conversion table sets the monthly maximum at 10.`
        : `Your final monthly assessment of ${detail.monthly_contribution} star(s) includes an approved adjustment. No weekly research record is available for this month.`}>
        <Head cols={['Week', 'Dates', 'Eligible days', 'Total hours', 'Daily average', 'Weekly stars']} />
        <tbody className="divide-y divide-slate-100" data-testid={`detail-${code}`}>
          {detail.rows.map((r) => (
            <tr key={r.week}>
              <td className="px-3 py-2 text-slate-700">Week {r.week}</td>
              <td className="px-3 py-2 text-slate-600 whitespace-pre-line">{r.label || r.dates}</td>
              <td className="px-3 py-2 text-slate-600">{r.eligible_days ?? 'No record'}</td>
              <td className="px-3 py-2 text-slate-600">{hhmm(r.total_hhmm)}</td>
              <td className="px-3 py-2 text-slate-600">{hhmm(r.average_hhmm)}</td>
              <td className="px-3 py-2">
                {r.stars === null || r.stars === undefined
                  ? <span className="text-slate-400">Not available</span>
                  : <Stars v={r.stars} />}
              </td>
            </tr>
          ))}
        </tbody>
      </Shell>
    );
  }

  if (detail.type === 'dates') {
    return (
      <Shell note={`Monthly contribution: ${detail.rows.reduce((a, r) => a + (r.stars || 0), 0)} star(s).`}>
        <Head cols={['Date', 'Day type', 'Stars']} />
        <tbody className="divide-y divide-slate-100" data-testid={`detail-${code}`}>
          {detail.rows.map((r) => (
            <tr key={r.date}>
              <td className="px-3 py-2 text-slate-700">{r.date}</td>
              <td className="px-3 py-2 text-slate-600">{r.kind}</td>
              <td className="px-3 py-2"><Stars v={r.stars} /></td>
            </tr>
          ))}
        </tbody>
      </Shell>
    );
  }

  if (detail.type === 'emergency') {
    return (
      <Shell note={`Total ${detail.equivalent_total} equivalent day(s). Up to ${detail.allowance} qualifying days are allowed in a month.`}>
        <Head cols={['Date', 'Duration', 'Equivalent days']} />
        <tbody className="divide-y divide-slate-100" data-testid={`detail-${code}`}>
          {detail.rows.map((r, i) => (
            <tr key={`${r.date}-${i}`}>
              <td className="px-3 py-2 text-slate-700">{r.date}</td>
              <td className="px-3 py-2 text-slate-600">{r.duration}</td>
              <td className="px-3 py-2 text-slate-600 tabular-nums">{r.equivalent}</td>
            </tr>
          ))}
        </tbody>
      </Shell>
    );
  }

  if (detail.type === 'late') {
    return (
      <div className="px-4 sm:px-6 pb-5" data-testid={`detail-${code}`}>
        <div className="rounded-lg bg-rose-50/60 border border-rose-100 px-4 py-3">
          <p className="text-sm text-rose-900">
            <span className="font-semibold">
              {detail.counted} qualifying late arrival{detail.counted === 1 ? '' : 's'} counted.
            </span>{' '}
            The monthly allowance is {detail.allowance}.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {detail.rows.map((r) => (
              <span key={r.date}
                    className={`rounded-md border px-3 py-1.5 text-xs ${r.counted
                      ? 'border-rose-200 bg-white text-slate-700'
                      : 'border-slate-200 bg-slate-50 text-slate-500'}`}>
                {r.date} · {r.check_in}
                <span className="text-slate-400"> (reporting {r.reporting_time})</span>
                {!r.counted && <span className="ml-1 text-slate-400">· not counted</span>}
              </span>
            ))}
          </div>
        </div>
      </div>
    );
  }

  return null;
};
