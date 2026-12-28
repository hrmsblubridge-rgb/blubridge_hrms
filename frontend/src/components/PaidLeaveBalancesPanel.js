import { useState, useEffect, useCallback, useMemo } from 'react';
import axios from 'axios';
import { Search, ChevronUp, ChevronDown, Loader2, History } from 'lucide-react';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from './ui/dialog';
import { useAuth } from '../contexts/AuthContext';
import { formatDate } from '../lib/dateFormat';
import { PaidLeaveHistoryDialogBody, num } from './PaidLeaveHistory';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const PAGE_SIZE = 25;

/** Admin/HR: confirmed employees and their current paid leave balance (read-only).
 *  Clicking a row opens the detailed history pop-up. */
export const PaidLeaveBalancesPanel = ({ year }) => {
  const { getAuthHeaders } = useAuth();
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [department, setDepartment] = useState('all');
  const [team, setTeam] = useState('all');
  const [status, setStatus] = useState('active');
  const [sort, setSort] = useState({ key: 'emp_name', dir: 'asc' });
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const r = await axios.get(`${API}/admin/paid-leave/balances`, {
        headers: getAuthHeaders(), params: { status },
      });
      setRows(Array.isArray(r.data) ? r.data : []);
    } catch { setRows([]); } finally { setLoading(false); }
  }, [getAuthHeaders, status]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { setPage(1); }, [search, department, team, status, sort]);

  const departments = useMemo(() => Array.from(new Set(rows.map((r) => r.department).filter(Boolean))).sort(), [rows]);
  const teams = useMemo(() => Array.from(new Set(rows.filter((r) => department === 'all' || r.department === department)
    .map((r) => r.team).filter(Boolean))).sort(), [rows, department]);

  // Filter and sort the COMPLETE matching dataset before paginating.
  const view = useMemo(() => {
    const q = search.trim().toLowerCase();
    let list = rows.filter((r) =>
      (department === 'all' || r.department === department)
      && (team === 'all' || r.team === team)
      && (!q || [r.emp_name, r.emp_code, r.department, r.team].some((v) => String(v || '').toLowerCase().includes(q))));
    const { key, dir } = sort;
    list = [...list].sort((a, b) => {
      const av = a[key], bv = b[key];
      const cmp = typeof av === 'number' && typeof bv === 'number'
        ? av - bv : String(av ?? '').localeCompare(String(bv ?? ''));
      return dir === 'asc' ? cmp : -cmp;
    });
    return list;
  }, [rows, search, department, team, sort]);

  const pages = Math.max(1, Math.ceil(view.length / PAGE_SIZE));
  const pageRows = view.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  const th = (key, label, align = 'left') => (
    <th className={`px-3 py-2 text-${align} cursor-pointer select-none`} data-testid={`plb-sort-${key}`}
      onClick={() => setSort((s) => ({ key, dir: s.key === key && s.dir === 'asc' ? 'desc' : 'asc' }))}>
      <span className="inline-flex items-center gap-1">{label}
        {sort.key === key && (sort.dir === 'asc' ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />)}
      </span>
    </th>
  );

  return (
    <div className="rounded-xl border border-slate-200 bg-white overflow-hidden" data-testid="pl-balances-panel">
      <div className="px-4 py-3 border-b border-slate-100 flex flex-wrap items-end gap-3">
        <div>
          <p className="text-sm font-semibold text-slate-800">Employee Paid Leave Balances</p>
          <p className="text-[11px] text-slate-500">Current available paid leave. Click an employee for the full history.</p>
        </div>
        <Badge className="bg-slate-100 text-slate-600 border-slate-200 text-[11px]" data-testid="plb-count">{view.length} employee(s)</Badge>
        <div className="flex flex-wrap items-end gap-3 ml-auto">
          <div>
            <Label className="text-xs text-slate-600 mb-1 block">Department</Label>
            <Select value={department} onValueChange={(v) => { setDepartment(v); setTeam('all'); }}>
              <SelectTrigger className="rounded-lg w-44 h-9" data-testid="plb-department"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All departments</SelectItem>
                {departments.map((d) => <SelectItem key={d} value={d}>{d}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="text-xs text-slate-600 mb-1 block">Team</Label>
            <Select value={team} onValueChange={setTeam}>
              <SelectTrigger className="rounded-lg w-40 h-9" data-testid="plb-team"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All teams</SelectItem>
                {teams.map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="text-xs text-slate-600 mb-1 block">Employee status</Label>
            <Select value={status} onValueChange={setStatus}>
              <SelectTrigger className="rounded-lg w-36 h-9" data-testid="plb-status"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="active">Active</SelectItem>
                <SelectItem value="all">All (incl. inactive)</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="text-xs text-slate-600 mb-1 block">Search</Label>
            <div className="relative">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name, ID, department"
                className="rounded-lg pl-9 w-56 h-9" data-testid="plb-search" />
            </div>
          </div>
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full text-[13px]" data-testid="pl-balances-table">
          <thead className="bg-slate-50 text-slate-600">
            <tr>
              {th('emp_name', 'Employee')}
              {th('department', 'Department')}
              {th('team', 'Team')}
              {th('confirmation_date', 'Confirmation Date')}
              {th('employee_status', 'Status')}
              {th('available_paid_leave', 'Current Available Paid Leave', 'center')}
              <th className="px-3 py-2 text-center">History</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {loading && <tr><td colSpan="7" className="px-3 py-8 text-center text-slate-400"><Loader2 className="w-4 h-4 animate-spin inline mr-2" />Loading…</td></tr>}
            {!loading && pageRows.length === 0 && (
              <tr><td colSpan="7" className="px-3 py-8 text-center text-slate-400" data-testid="plb-empty">No matching employees</td></tr>
            )}
            {!loading && pageRows.map((r) => (
              <tr key={r.employee_id} className="hover:bg-slate-50 cursor-pointer" data-testid={`plb-row-${r.employee_id}`}
                onClick={() => setSelected(r)}>
                <td className="px-3 py-2">
                  <span className="font-medium text-slate-800">{r.emp_name}</span>
                  <span className="block text-[11px] text-slate-400">{r.emp_code}</span>
                </td>
                <td className="px-3 py-2 text-slate-600">{r.department || '—'}</td>
                <td className="px-3 py-2 text-slate-600">{r.team || '—'}</td>
                <td className="px-3 py-2 text-slate-600">{r.confirmation_date ? formatDate(String(r.confirmation_date).slice(0, 10)) : '—'}</td>
                <td className="px-3 py-2 text-slate-600">{r.employee_status || '—'}</td>
                <td className="px-3 py-2 text-center font-semibold" data-testid={`plb-balance-${r.employee_id}`}>{num(r.available_paid_leave)}</td>
                <td className="px-3 py-2 text-center">
                  <Button size="sm" variant="outline" className="rounded-lg h-8"
                    onClick={(e) => { e.stopPropagation(); setSelected(r); }}
                    data-testid={`plb-view-history-${r.employee_id}`}>
                    <History className="w-3.5 h-3.5 mr-1" /> View History
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pages > 1 && (
        <div className="px-4 py-3 border-t border-slate-100 flex items-center justify-between">
          <span className="text-xs text-slate-500" data-testid="plb-page-info">Page {page} of {pages}</span>
          <div className="flex gap-2">
            <Button size="sm" variant="outline" className="rounded-lg" disabled={page === 1} onClick={() => setPage((p) => p - 1)} data-testid="plb-prev">Previous</Button>
            <Button size="sm" variant="outline" className="rounded-lg" disabled={page === pages} onClick={() => setPage((p) => p + 1)} data-testid="plb-next">Next</Button>
          </div>
        </div>
      )}

      <Dialog open={!!selected} onOpenChange={(o) => { if (!o) setSelected(null); }}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-5xl max-h-[88vh] overflow-y-auto" data-testid="pl-employee-history-dialog">
          <DialogHeader>
            <DialogTitle style={{ fontFamily: 'Outfit' }}>
              {selected?.emp_name} <span className="text-slate-400 text-sm font-normal">({selected?.emp_code})</span>
            </DialogTitle>
            <DialogDescription>
              {[selected?.department, selected?.team].filter(Boolean).join(' · ') || '—'}
              {' · '}Current available paid leave: <strong>{num(selected?.available_paid_leave)}</strong>
              {selected?.confirmation_date ? ` · Confirmed ${formatDate(String(selected.confirmation_date).slice(0, 10))}` : ''}
            </DialogDescription>
          </DialogHeader>
          {selected && <PaidLeaveHistoryDialogBody employeeId={selected.employee_id} defaultYear={year} />}
        </DialogContent>
      </Dialog>
    </div>
  );
};
