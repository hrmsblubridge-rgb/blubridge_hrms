import { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import { Loader2, CalendarClock } from 'lucide-react';
import { Label } from './ui/label';
import { Badge } from './ui/badge';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { useAuth } from '../contexts/AuthContext';
import { PaidLeaveHistoryTable, MONTHS, num } from './PaidLeaveHistory';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

/** Employee: own paid leave history shown inline (no pop-up). Read-only. */
export const EmployeePaidLeavePanel = () => {
  const { getAuthHeaders } = useAuth();
  const now = new Date();
  const [year, setYear] = useState(now.getFullYear());
  const [month, setMonth] = useState('all');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r = await axios.get(`${API}/employee/paid-leave/history`, {
        headers: getAuthHeaders(),
        params: { year, ...(month === 'all' ? {} : { month: Number(month) }) },
      });
      setData(r.data);
    } catch { setData(null); } finally { setLoading(false); }
  }, [getAuthHeaders, year, month]);

  useEffect(() => { load(); }, [load]);

  const s = data?.summary || {};
  const prevLabel = MONTHS[(now.getMonth() + 11) % 12];
  const curLabel = MONTHS[now.getMonth()];
  const years = Array.from(new Set([...(data?.available_years || []), now.getFullYear(), now.getFullYear() - 1])).sort();

  return (
    <div className="space-y-5" data-testid="employee-paid-leave-panel">
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="card-premium p-5" data-testid="emp-pl-carry">
          <p className="text-xs text-slate-500">{month === 'all' ? `Opening balance ${year}` : `${prevLabel} remaining / carry forward`}</p>
          <p className="text-2xl font-semibold text-slate-900 mt-1">{num(s.opening)}<span className="text-sm text-slate-500 ml-1">day(s)</span></p>
        </div>
        <div className="card-premium p-5" data-testid="emp-pl-credited">
          <p className="text-xs text-slate-500">{month === 'all' ? `Credited in ${year}` : `${MONTHS[Number(month) - 1]} paid leave credit`}</p>
          <p className="text-2xl font-semibold text-emerald-700 mt-1">{num(s.credited)}<span className="text-sm text-slate-500 ml-1">day(s)</span></p>
          {s.corrections ? <p className="text-[11px] text-slate-500 mt-1">Corrections {num(s.corrections)}</p> : null}
        </div>
        <div className="card-premium p-5" data-testid="emp-pl-available">
          <p className="text-xs text-slate-500">Current available paid leave</p>
          <p className="text-2xl font-semibold text-[#063c88] mt-1">{num(s.available_now)}<span className="text-sm text-slate-500 ml-1">day(s)</span></p>
          <p className="text-[11px] text-slate-500 mt-1">
            Used {num(s.used)} · Reserved (pending) {num(s.reserved)} · Returned {num(s.returned)}
            {s.expired ? ` · Expired ${num(s.expired)}` : ''}
          </p>
          {s.spendable_now !== undefined && s.spendable_now !== s.available_now && (
            <p className="text-[11px] text-amber-700 mt-1" data-testid="emp-pl-spendable-note">
              Spendable today: {num(s.spendable_now)} — unused {year - 1} paid leave expired on 31 December.
            </p>
          )}
        </div>
      </div>

      {data?.advance?.target_month && data.advance.used > 0 && (
        <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-4 flex items-start gap-3" data-testid="emp-pl-advance">
          <CalendarClock className="w-4 h-4 text-amber-700 mt-0.5" />
          <p className="text-xs text-amber-800">
            Advance commitment: <strong>{num(data.advance.used)} day(s)</strong> already committed against{' '}
            {MONTHS[Number(String(data.advance.target_month).slice(5, 7)) - 1]} {String(data.advance.target_month).slice(0, 4)}.
            It settles automatically when that month's paid leave is credited.
          </p>
        </div>
      )}

      <div className="card-premium overflow-hidden">
        <div className="p-4 sm:p-5 border-b border-slate-100 flex flex-wrap items-end gap-3">
          <div>
            <p className="text-sm font-semibold text-slate-800">My paid leave history</p>
            <p className="text-[11px] text-slate-500">Every credit, use, return and expiry recorded on your balance.</p>
          </div>
          <div className="flex flex-wrap items-end gap-3 ml-auto">
            <div>
              <Label className="text-xs text-slate-600 mb-1 block">Year</Label>
              <Select value={String(year)} onValueChange={(v) => setYear(Number(v))}>
                <SelectTrigger className="rounded-lg w-28 h-9" data-testid="emp-pl-year"><SelectValue /></SelectTrigger>
                <SelectContent>{years.map((y) => <SelectItem key={y} value={String(y)}>{y}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-xs text-slate-600 mb-1 block">Month</Label>
              <Select value={month} onValueChange={setMonth}>
                <SelectTrigger className="rounded-lg w-40 h-9" data-testid="emp-pl-month"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All months</SelectItem>
                  {MONTHS.map((m, i) => <SelectItem key={m} value={String(i + 1)}>{m}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <Badge className="bg-slate-100 text-slate-600 border-slate-200 text-[11px]" data-testid="emp-pl-readonly">Read-only</Badge>
          </div>
        </div>
        <div className="p-4 sm:p-5">
          {loading && !data ? (
            <div className="flex items-center justify-center h-32 text-slate-400">
              <Loader2 className="w-5 h-5 animate-spin mr-2" /> Loading…
            </div>
          ) : (
            <PaidLeaveHistoryTable data={data} loading={loading} testid="emp-pl-history-table" />
          )}
          <p className="text-[11px] text-slate-500 mt-3">
            Next month's credit is not shown as available balance — it becomes spendable only once it is actually credited.
            {' '}{curLabel} {year}: credited amounts above are the real posted transactions.
          </p>
        </div>
      </div>
    </div>
  );
};
