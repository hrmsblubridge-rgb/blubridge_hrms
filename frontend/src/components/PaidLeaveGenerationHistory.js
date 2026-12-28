import { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import { Loader2 } from 'lucide-react';
import { Badge } from './ui/badge';
import { useAuth } from '../contexts/AuthContext';
import { formatDate } from '../lib/dateFormat';
import { MONTHS } from './PaidLeaveHistory';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const STATE_BADGE = {
  not_generated: 'bg-slate-100 text-slate-600 border-slate-200',
  generating: 'bg-blue-50 text-blue-700 border-blue-200',
  open: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  frozen: 'bg-amber-50 text-amber-700 border-amber-200',
  legacy_closed: 'bg-slate-100 text-slate-500 border-slate-200',
};

const val = (v) => (v === null || v === undefined ? <span className="text-slate-400">Not recorded</span> : v);

/** Admin/HR: read-only record of every month's paid leave generation. */
export const PaidLeaveGenerationHistory = ({ year }) => {
  const { getAuthHeaders } = useAuth();
  const [months, setMonths] = useState([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r = await axios.get(`${API}/admin/paid-leave/generation-history`, {
        headers: getAuthHeaders(), params: { year },
      });
      setMonths(r.data?.months || []);
    } catch { setMonths([]); } finally { setLoading(false); }
  }, [getAuthHeaders, year]);

  useEffect(() => { load(); }, [load]);

  return (
    <div className="rounded-xl border border-slate-200 bg-white overflow-hidden" data-testid="pl-generation-history">
      <div className="px-4 py-3 border-b border-slate-100 flex flex-wrap items-center gap-2">
        <div>
          <p className="text-sm font-semibold text-slate-800">Monthly Generation History — {year}</p>
          <p className="text-[11px] text-slate-500">Recorded generation runs only. Viewing this never credits, freezes or expires anything.</p>
        </div>
        <Badge className="bg-slate-100 text-slate-600 border-slate-200 text-[11px] ml-auto" data-testid="plgh-readonly">Read-only</Badge>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-[12px]" data-testid="pl-generation-history-table">
          <thead className="bg-slate-50 text-slate-600">
            <tr>
              <th className="px-3 py-2 text-left">Entitlement Month</th>
              <th className="px-3 py-2 text-left">State</th>
              <th className="px-3 py-2 text-left">Source</th>
              <th className="px-3 py-2 text-left">Generated at</th>
              <th className="px-3 py-2 text-center">Eligible</th>
              <th className="px-3 py-2 text-center">Credited</th>
              <th className="px-3 py-2 text-center">Already credited</th>
              <th className="px-3 py-2 text-center">Failed / review</th>
              <th className="px-3 py-2 text-center">Supplemental</th>
              <th className="px-3 py-2 text-center">Catch-up</th>
              <th className="px-3 py-2 text-left">Freeze</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {loading && <tr><td colSpan="11" className="px-3 py-8 text-center text-slate-400"><Loader2 className="w-4 h-4 animate-spin inline mr-2" />Loading…</td></tr>}
            {!loading && months.map((m) => {
              const supplemental = (m.supplemental_runs || []).reduce((s, r) => s + (r.credited || 0), 0);
              const catchup = (m.catchup_runs || []).reduce((s, r) => s + (r.credited || 0), 0);
              return (
                <tr key={m.month} className="hover:bg-slate-50" data-testid={`plgh-row-${m.month}`}>
                  <td className="px-3 py-2 whitespace-nowrap font-medium text-slate-800">{MONTHS[m.month - 1]} {m.year}</td>
                  <td className="px-3 py-2"><Badge className={`${STATE_BADGE[m.state] || STATE_BADGE.not_generated} text-[11px]`}>{m.state_label}</Badge></td>
                  <td className="px-3 py-2 text-slate-600">
                    {m.generation ? (m.source_label || (m.generation.legacy ? 'Legacy generation' : 'Manual generation')) : <span className="text-slate-400">—</span>}
                    {m.generation?.performed_by_name ? <span className="block text-[11px] text-slate-400">by {m.generation.performed_by_name}</span> : null}
                  </td>
                  <td className="px-3 py-2 text-slate-600">{m.completed_at ? formatDate(String(m.completed_at).slice(0, 10)) : <span className="text-slate-400">—</span>}</td>
                  <td className="px-3 py-2 text-center">{m.generation ? val(m.eligible) : '—'}</td>
                  <td className="px-3 py-2 text-center text-emerald-700">{m.generation ? val(m.credited) : '—'}</td>
                  <td className="px-3 py-2 text-center">{m.generation ? val(m.already_credited) : '—'}</td>
                  <td className="px-3 py-2 text-center text-red-600">{m.generation ? val(m.failed) : '—'}</td>
                  <td className="px-3 py-2 text-center">{supplemental || '—'}</td>
                  <td className="px-3 py-2 text-center" data-testid={`plgh-catchup-${m.month}`}>
                    {catchup || m.catchup_credited || '—'}
                    {m.catchup_under_review ? <span className="block text-[11px] text-amber-600">{m.catchup_under_review} under review</span> : null}
                  </td>
                  <td className="px-3 py-2 text-slate-600">
                    {m.freeze ? <>frozen by {m.freeze.by_name}<span className="block text-[11px] text-slate-400">{formatDate(String(m.freeze.at).slice(0, 10))}</span></> : <span className="text-slate-400">—</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
};
