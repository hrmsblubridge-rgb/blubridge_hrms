import { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import { Loader2 } from 'lucide-react';
import { Label } from './ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Badge } from './ui/badge';
import { useAuth } from '../contexts/AuthContext';
import { formatDate } from '../lib/dateFormat';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
export const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
export const num = (v) => (v === null || v === undefined ? '—' : (Number(v) % 1 === 0 ? String(Number(v)) : Number(v).toFixed(1)));

const KIND_TONE = {
  credit: 'text-emerald-700', used: 'text-red-600', reserved: 'text-amber-600',
  return: 'text-blue-700', expiry: 'text-slate-500', adjustment: 'text-slate-700',
};

export const PaidLeaveHistoryTable = ({ data, loading, testid = 'pl-history-table' }) => (
  <div className="overflow-x-auto rounded-lg border border-slate-200">
    <table className="w-full text-[12px]" data-testid={testid}>
      <thead className="bg-slate-50 text-slate-600">
        <tr>
          <th className="px-3 py-2 text-left">Date</th>
          <th className="px-3 py-2 text-left">Entitlement Month</th>
          <th className="px-3 py-2 text-left">Transaction</th>
          <th className="px-3 py-2 text-center">Opening</th>
          <th className="px-3 py-2 text-center">Credit</th>
          <th className="px-3 py-2 text-center">Used</th>
          <th className="px-3 py-2 text-center">Adjustment / Return / Expiry</th>
          <th className="px-3 py-2 text-center">Available After</th>
        </tr>
      </thead>
      <tbody className="divide-y divide-slate-100">
        {loading && (
          <tr><td colSpan="8" className="px-3 py-6 text-center text-slate-400">
            <Loader2 className="w-4 h-4 animate-spin inline mr-2" />Loading…</td></tr>
        )}
        {!loading && (data?.rows || []).length === 0 && (
          <tr><td colSpan="8" className="px-3 py-6 text-center text-slate-400" data-testid={`${testid}-empty`}>
            No recorded paid leave transactions for this period. Earlier information is unavailable rather than zero.
          </td></tr>
        )}
        {!loading && (data?.rows || []).map((r) => (
          <tr key={r.id} className="hover:bg-slate-50" data-testid={`${testid}-row-${r.id}`}>
            <td className="px-3 py-2 whitespace-nowrap">{formatDate(r.date)}</td>
            <td className="px-3 py-2 whitespace-nowrap text-slate-600">{r.entitlement_label}</td>
            <td className="px-3 py-2">
              <span className={`font-medium ${KIND_TONE[r.kind] || 'text-slate-700'}`}>{r.description}</span>
              {r.note && <span className="block text-[11px] text-slate-400">{r.note}</span>}
            </td>
            <td className="px-3 py-2 text-center">{num(r.opening)}</td>
            <td className="px-3 py-2 text-center text-emerald-700">{r.credit ? num(r.credit) : '—'}</td>
            <td className="px-3 py-2 text-center text-red-600">{r.used || r.reserved ? num(r.used + r.reserved) : '—'}</td>
            <td className="px-3 py-2 text-center">
              {r.returned ? <span className="text-blue-700">+{num(r.returned)}</span>
                : r.expired ? <span className="text-slate-500">−{num(r.expired)}</span>
                  : r.adjustment ? <span>{r.adjustment > 0 ? '+' : ''}{num(r.adjustment)}</span> : '—'}
            </td>
            <td className="px-3 py-2 text-center font-semibold">{num(r.available_after)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

export const PaidLeaveSummaryCards = ({ summary, testid = 'pl-history-summary' }) => (
  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[12px]" data-testid={testid}>
    {[['Opening / Carry forward', summary?.opening], ['Credited', summary?.credited],
      ['Used', summary?.used], ['Reserved (pending)', summary?.reserved],
      ['Returned', summary?.returned], ['Corrections', summary?.corrections],
      ['Expired', summary?.expired], ['Available now', summary?.available_now]].map(([k, v]) => (
      <div key={k} className="rounded-lg border border-slate-200 bg-white px-3 py-2">
        <p className="text-[11px] text-slate-500">{k}</p>
        <p className="font-semibold text-slate-800">{num(v)}</p>
      </div>
    ))}
  </div>
);

/** Admin: centered read-only pop-up with one employee's full paid leave history. */
export const PaidLeaveHistoryDialogBody = ({ employeeId, defaultYear }) => {
  const { getAuthHeaders } = useAuth();
  const now = new Date();
  const [year, setYear] = useState(defaultYear || now.getFullYear());
  const [month, setMonth] = useState('all');
  const [kind, setKind] = useState('all');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    if (!employeeId) return;
    setLoading(true);
    try {
      const r = await axios.get(`${API}/admin/paid-leave/employee-history`, {
        headers: getAuthHeaders(),
        params: { employee_id: employeeId, year, ...(month === 'all' ? {} : { month: Number(month) }) },
      });
      setData(r.data);
    } catch { setData(null); } finally { setLoading(false); }
  }, [employeeId, year, month, getAuthHeaders]);

  useEffect(() => { load(); }, [load]);

  const years = data?.available_years?.length ? data.available_years : [now.getFullYear()];
  const allYears = Array.from(new Set([...years, now.getFullYear(), now.getFullYear() - 1])).sort();
  const shown = kind === 'all' ? data : { ...data, rows: (data?.rows || []).filter((r) => r.kind === kind) };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <Label className="text-xs text-slate-600 mb-1 block">Year</Label>
          <Select value={String(year)} onValueChange={(v) => setYear(Number(v))}>
            <SelectTrigger className="rounded-lg w-28 h-9" data-testid="pl-hist-year"><SelectValue /></SelectTrigger>
            <SelectContent>{allYears.map((y) => <SelectItem key={y} value={String(y)}>{y}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        <div>
          <Label className="text-xs text-slate-600 mb-1 block">Month</Label>
          <Select value={month} onValueChange={setMonth}>
            <SelectTrigger className="rounded-lg w-40 h-9" data-testid="pl-hist-month"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All months</SelectItem>
              {MONTHS.map((m, i) => <SelectItem key={m} value={String(i + 1)}>{m}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div>
          <Label className="text-xs text-slate-600 mb-1 block">Transaction type</Label>
          <Select value={kind} onValueChange={setKind}>
            <SelectTrigger className="rounded-lg w-44 h-9" data-testid="pl-hist-kind"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All transactions</SelectItem>
              <SelectItem value="credit">Credits</SelectItem>
              <SelectItem value="used">Paid leave used</SelectItem>
              <SelectItem value="reserved">Reservations</SelectItem>
              <SelectItem value="return">Returns</SelectItem>
              <SelectItem value="adjustment">Adjustments</SelectItem>
              <SelectItem value="expiry">Year-end expiry</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <Badge className="bg-slate-100 text-slate-600 border-slate-200 text-[11px] ml-auto" data-testid="pl-hist-readonly">Read-only view</Badge>
      </div>
      <PaidLeaveSummaryCards summary={data?.summary} />
      <PaidLeaveHistoryTable data={shown} loading={loading} testid="pl-admin-history-table" />
    </div>
  );
};
