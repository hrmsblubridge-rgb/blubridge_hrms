import { useState, useEffect, useCallback, useMemo } from 'react';
import { useAuth } from '../contexts/AuthContext';
import axios from 'axios';
import { toast } from 'sonner';
import {
  Wallet, Sparkles, Download, Upload, History, Lock, CheckCircle2, AlertTriangle,
  UserPlus, Search, Info, ChevronUp, ChevronDown, Loader2,
} from 'lucide-react';
import { Button } from './ui/button';
import { Label } from './ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Badge } from './ui/badge';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter, DialogDescription } from './ui/dialog';
import { Input } from './ui/input';
import { Textarea } from './ui/textarea';
import { formatDate } from '../lib/dateFormat';
import { PaidLeaveBalancesPanel } from './PaidLeaveBalancesPanel';
import { PaidLeaveGenerationHistory } from './PaidLeaveGenerationHistory';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const ALL_MONTHS = 'all';
const PAGE_SIZE = 25;

const STATE_STYLE = {
  not_generated: { badge: 'bg-slate-100 text-slate-700 border-slate-200', icon: Wallet, tone: 'text-slate-600' },
  generating: { badge: 'bg-blue-100 text-blue-700 border-blue-200', icon: Loader2, tone: 'text-blue-600' },
  open: { badge: 'bg-emerald-100 text-emerald-700 border-emerald-200', icon: CheckCircle2, tone: 'text-emerald-600' },
  frozen: { badge: 'bg-amber-100 text-amber-700 border-amber-200', icon: Lock, tone: 'text-amber-600' },
  legacy_closed: { badge: 'bg-slate-200 text-slate-700 border-slate-300', icon: Lock, tone: 'text-slate-600' },
  annual: { badge: 'bg-violet-100 text-violet-700 border-violet-200', icon: Info, tone: 'text-violet-600' },
};

const num = (v) => (v === null || v === undefined ? '—' : (Number(v) % 1 === 0 ? Number(v) : Number(v).toFixed(1)));

const ActionButton = ({ allowed, reason, children, ...props }) => (
  <span title={allowed ? '' : (reason || '')} className="inline-flex">
    <Button {...props} disabled={props.disabled || !allowed}>{children}</Button>
  </span>
);

export const PaidLeaveManagement = () => {
  const { getAuthHeaders } = useAuth();
  const now = new Date();
  const [month, setMonth] = useState(String(now.getMonth() + 1));
  const [year, setYear] = useState(now.getFullYear());
  const [search, setSearch] = useState('');
  const [period, setPeriod] = useState(null);
  const [report, setReport] = useState(null);
  const [busy, setBusy] = useState('');            // section-level action loading
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState({ key: 'emp_name', dir: 'asc' });

  const [generateOpen, setGenerateOpen] = useState(false);
  const [generateResult, setGenerateResult] = useState(null);
  const [correctionOpen, setCorrectionOpen] = useState(false);
  const [file, setFile] = useState(null);
  const [preview, setPreview] = useState(null);
  const [reason, setReason] = useState('');
  const [newlyOpen, setNewlyOpen] = useState(false);
  const [newly, setNewly] = useState(null);
  const [freezeOpen, setFreezeOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [history, setHistory] = useState([]);
  const [detail, setDetail] = useState(null);

  const years = [now.getFullYear() - 2, now.getFullYear() - 1, now.getFullYear(), now.getFullYear() + 1];
  const monthNum = month === ALL_MONTHS ? null : Number(month);
  const periodLabel = monthNum ? `${MONTHS[monthNum - 1]} ${year}` : `${year} — All months`;

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const params = { year, ...(monthNum ? { month: monthNum } : {}) };
      const [p, r] = await Promise.all([
        axios.get(`${API}/admin/paid-leave/period`, { headers: getAuthHeaders(), params }),
        axios.get(`${API}/admin/paid-leave/report`, { headers: getAuthHeaders(), params: { ...params, search: search || undefined } }),
      ]);
      setPeriod(p.data);
      setReport(r.data);
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Failed to load paid leave data');
      setPeriod(null); setReport(null);
    } finally { setLoading(false); }
  }, [getAuthHeaders, year, monthNum, search]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { setPage(1); }, [search, sort, year, month]);

  const rows = useMemo(() => {
    const list = [...(report?.rows || [])];
    const { key, dir } = sort;
    list.sort((a, b) => {
      const av = a[key], bv = b[key];
      const cmp = typeof av === 'number' || typeof bv === 'number'
        ? (Number(av || 0) - Number(bv || 0))
        : String(av || '').localeCompare(String(bv || ''));
      return dir === 'asc' ? cmp : -cmp;
    });
    return list;
  }, [report, sort]);
  const pageRows = rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));

  const run = async (label, fn) => {
    setBusy(label);
    try { await fn(); } finally { setBusy(''); }
  };

  const doGenerate = () => run('Generating', async () => {
    try {
      const r = await axios.post(`${API}/admin/paid-leave/generate`, { year, month: monthNum }, { headers: getAuthHeaders() });
      setGenerateResult(r.data);
      toast.success(r.data.message);
      refresh();
    } catch (e) { toast.error(e.response?.data?.detail || 'Generation failed'); }
  });

  const doExport = () => run('Preparing', async () => {
    try {
      const resp = await axios.get(`${API}/admin/paid-leave/export`, {
        headers: getAuthHeaders(),
        params: { year, ...(monthNum ? { month: monthNum } : {}), search: search || undefined },
        responseType: 'blob',
      });
      const url = window.URL.createObjectURL(new Blob([resp.data]));
      const a = document.createElement('a');
      a.href = url;
      a.download = `paid_leave_${year}${monthNum ? `_${String(monthNum).padStart(2, '0')}` : ''}.xlsx`;
      document.body.appendChild(a); a.click(); document.body.removeChild(a);
      window.URL.revokeObjectURL(url);
      toast.success('Excel downloaded');
    } catch (e) { toast.error(e.response?.data?.detail || 'Download failed'); }
  });

  const doPreview = (f) => run('Validating', async () => {
    const fd = new FormData();
    fd.append('file', f);
    try {
      const r = await axios.post(`${API}/admin/paid-leave/import/preview?year=${year}&month=${monthNum}`, fd,
        { headers: { ...getAuthHeaders(), 'Content-Type': 'multipart/form-data' } });
      setPreview(r.data);
    } catch (e) {
      setPreview(null);
      toast.error(e.response?.data?.detail || 'The file could not be validated');
    }
  });

  const doApply = () => run('Applying', async () => {
    const fd = new FormData();
    fd.append('file', file);
    try {
      const r = await axios.post(`${API}/admin/paid-leave/import/confirm?year=${year}&month=${monthNum}&reason=${encodeURIComponent(reason)}`, fd,
        { headers: { ...getAuthHeaders(), 'Content-Type': 'multipart/form-data' } });
      if (r.data.success) {
        toast.success(r.data.message);
        setCorrectionOpen(false); setFile(null); setPreview(null); setReason('');
        refresh();
      } else {
        setPreview(r.data);
        toast.error(r.data.message);
      }
    } catch (e) { toast.error(e.response?.data?.detail || 'Corrections could not be applied'); }
  });

  const openNewly = async () => {
    setNewlyOpen(true); setNewly(null);
    try {
      const r = await axios.get(`${API}/admin/paid-leave/newly-confirmed`, { headers: getAuthHeaders(), params: { year, month: monthNum } });
      setNewly(r.data);
    } catch { setNewly({ count: 0, employees: [] }); }
  };

  const doCreditNewly = () => run('Crediting', async () => {
    try {
      const r = await axios.post(`${API}/admin/paid-leave/credit-newly-confirmed`, { year, month: monthNum }, { headers: getAuthHeaders() });
      toast.success(r.data.message);
      setNewlyOpen(false); refresh();
    } catch (e) { toast.error(e.response?.data?.detail || 'Supplemental credit failed'); }
  });

  const doFreeze = () => run('Freezing', async () => {
    try {
      const r = await axios.post(`${API}/admin/paid-leave/freeze`, { year, month: monthNum }, { headers: getAuthHeaders() });
      toast.success(r.data.message);
      setFreezeOpen(false); refresh();
    } catch (e) { toast.error(e.response?.data?.detail || 'Freeze failed'); }
  });

  const openHistory = async () => {
    setHistoryOpen(true);
    try {
      const r = await axios.get(`${API}/admin/paid-leave/history`, { headers: getAuthHeaders(), params: { year, ...(monthNum ? { month: monthNum } : {}) } });
      setHistory(r.data);
    } catch { setHistory([]); }
  };

  const openDetail = async (row) => {
    setDetail({ row, rows: null });
    try {
      const r = await axios.get(`${API}/admin/paid-leave/history`, { headers: getAuthHeaders(), params: { employee_id: row.employee_id, limit: 200 } });
      setDetail({ row, rows: r.data });
    } catch { setDetail({ row, rows: [] }); }
  };

  const state = period?.state || 'not_generated';
  const style = STATE_STYLE[state] || STATE_STYLE.not_generated;
  const StateIcon = style.icon;
  const reasons = period?.reasons || {};
  const sortBtn = (key, label, align = 'left') => (
    <th className={`text-${align} cursor-pointer select-none`} onClick={() => setSort((s) => ({ key, dir: s.key === key && s.dir === 'asc' ? 'desc' : 'asc' }))}
      data-testid={`pl-sort-${key}`}>
      <span className="inline-flex items-center gap-1">{label}
        {sort.key === key && (sort.dir === 'asc' ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />)}
      </span>
    </th>
  );

  return (
    <div className="p-4 sm:p-6 space-y-5" data-testid="paid-leave-management">
      {/* ---- Controls ---- */}
      <div className="flex flex-col xl:flex-row xl:items-end gap-4">
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <Label className="text-sm text-slate-600 mb-1.5 block font-medium">Year</Label>
            <Select value={String(year)} onValueChange={(v) => setYear(Number(v))}>
              <SelectTrigger className="rounded-lg w-28" data-testid="pl-year-select"><SelectValue /></SelectTrigger>
              <SelectContent>{years.map((y) => <SelectItem key={y} value={String(y)}>{y}</SelectItem>)}</SelectContent>
            </Select>
          </div>
          <div>
            <Label className="text-sm text-slate-600 mb-1.5 block font-medium">Month</Label>
            <Select value={month} onValueChange={setMonth}>
              <SelectTrigger className="rounded-lg w-44" data-testid="pl-month-select"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value={ALL_MONTHS}>All months (annual)</SelectItem>
                {MONTHS.map((mn, i) => <SelectItem key={i} value={String(i + 1)}>{mn}</SelectItem>)}
              </SelectContent>
            </Select>
          </div>
          <div>
            <Label className="text-sm text-slate-600 mb-1.5 block font-medium">Search</Label>
            <div className="relative">
              <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Employee or team"
                className="rounded-lg pl-9 w-56" data-testid="pl-search" />
            </div>
          </div>
        </div>
        <div className="flex flex-wrap gap-2 xl:ml-auto">
          <ActionButton allowed={!!period?.can_generate} reason={reasons.can_generate}
            onClick={() => { setGenerateResult(null); setGenerateOpen(true); }} disabled={!!busy}
            className="bg-[#063c88] hover:bg-[#052d66] text-white rounded-lg" data-testid="pl-generate-btn">
            <Sparkles className="w-4 h-4 mr-2" /> Generate Paid Leave
          </ActionButton>
          <ActionButton allowed variant="outline" onClick={doExport} disabled={!!busy}
            className="rounded-lg" data-testid="pl-download-btn">
            {busy === 'Preparing' ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Download className="w-4 h-4 mr-2" />} Download Excel
          </ActionButton>
          <ActionButton allowed={!!period?.can_import} reason={reasons.can_import}
            variant="outline" onClick={() => { setFile(null); setPreview(null); setReason(''); setCorrectionOpen(true); }}
            disabled={!!busy} className="rounded-lg" data-testid="pl-upload-btn">
            <Upload className="w-4 h-4 mr-2" /> Upload Corrections
          </ActionButton>
          <ActionButton allowed={!!period?.can_credit_new} reason={reasons.can_credit_new}
            variant="outline" onClick={openNewly} disabled={!!busy}
            className="rounded-lg" data-testid="pl-credit-new-btn">
            <UserPlus className="w-4 h-4 mr-2" /> Credit Newly Confirmed
            {period?.missing_credit_count > 0 && (
              <Badge className="ml-2 bg-amber-100 text-amber-800 border-amber-200" data-testid="pl-missing-count">{period.missing_credit_count}</Badge>
            )}
          </ActionButton>
          <ActionButton allowed={!!period?.can_freeze} reason={reasons.can_freeze}
            variant="outline" onClick={() => setFreezeOpen(true)} disabled={!!busy}
            className="rounded-lg" data-testid="pl-freeze-btn">
            <Lock className="w-4 h-4 mr-2" /> Freeze Month
          </ActionButton>
          <ActionButton allowed variant="outline" onClick={openHistory} className="rounded-lg" data-testid="pl-history-btn">
            <History className="w-4 h-4 mr-2" /> History
          </ActionButton>
        </div>
      </div>

      {/* ---- State banner ---- */}
      <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-col sm:flex-row sm:items-center gap-3" data-testid="pl-status-banner">
        <div className={`w-10 h-10 rounded-lg bg-white border border-slate-200 flex items-center justify-center ${style.tone}`}>
          <StateIcon className={`w-5 h-5 ${state === 'generating' ? 'animate-spin' : ''}`} />
        </div>
        <div className="min-w-0">
          <p className="text-sm font-semibold text-slate-900 flex flex-wrap items-center gap-2" data-testid="pl-state-label">
            {periodLabel}
            <Badge className={`${style.badge} text-[11px]`}>{period?.state_label || '—'}</Badge>
            {period?.legacy && <Badge className="bg-slate-100 text-slate-600 border-slate-200 text-[11px]">Legacy generation</Badge>}
            {report?.provisional && monthNum && <Badge className="bg-blue-50 text-blue-700 border-blue-200 text-[11px]">Provisional</Badge>}
          </p>
          <p className="text-xs text-slate-500 mt-0.5" data-testid="pl-state-detail">
            {monthNum ? (
              <>
                {period?.eligible_count ?? 0} eligible employee(s) · {period?.missing_credit_count ?? 0} awaiting this month's credit
                {period?.generation ? ` · credited ${period.generation.credited ?? 0}, already credited ${period.generation.already_credited ?? 0}, ineligible ${period.generation.ineligible ?? 0}, failed ${period.generation.failed ?? 0}` : ''}
                {period?.generation?.performed_by_name ? ` · by ${period.generation.performed_by_name}` : ''}
                {period?.freeze ? ` · frozen by ${period.freeze.by_name} on ${formatDate(String(period.freeze.at).split('T')[0])}` : ''}
              </>
            ) : 'Annual report — reporting and download only. Select a single month to run monthly actions.'}
          </p>
          {period?.frozen_message && <p className="text-xs text-amber-700 mt-1" data-testid="pl-frozen-note">{period.frozen_message}</p>}
          {period?.writes_paused && <p className="text-xs text-rose-700 mt-1 font-medium" data-testid="pl-paused-note">{period.pause_message}</p>}
        </div>
        {busy && <span className="sm:ml-auto text-xs font-medium text-[#063c88] flex items-center gap-2" data-testid="pl-busy"><Loader2 className="w-3.5 h-3.5 animate-spin" /> {busy}…</span>}
      </div>

      {/* ---- Report table ---- */}
      <div className="rounded-xl border border-slate-200 bg-white overflow-hidden">
        <div className="px-4 py-3 border-b border-slate-100 flex flex-wrap items-center gap-2">
          <p className="text-sm font-semibold text-slate-800">{monthNum ? 'Monthly paid leave' : 'Annual paid leave'} — {periodLabel}</p>
          <Badge className="bg-slate-100 text-slate-600 border-slate-200 text-[11px]" data-testid="pl-row-count">{rows.length} employee(s)</Badge>
          {report?.totals && (
            <span className="text-[11px] text-slate-500 ml-auto" data-testid="pl-totals">
              Credits {num(report.totals.standard_credit)} · Supplemental {num(report.totals.supplemental_credit)} · Corrections {num(report.totals.corrections)} · Used {num(report.totals.used)} · Reserved {num(report.totals.reserved)}
              {!monthNum && <> · Closing before expiry {num(report.totals.closing_before_expiry)} · Expired {num(report.totals.expired)} · Carry {num(report.totals.carry_to_next_year)}</>}
            </span>
          )}
        </div>
        <div className="overflow-x-auto">
          <table className="table-premium w-full text-sm" data-testid="pl-report-table">
            <thead>
              <tr>
                {sortBtn('emp_name', 'Employee')}
                {sortBtn('team', 'Team')}
                {monthNum ? <>
                  {sortBtn('opening', 'Opening', 'center')}
                  {sortBtn('standard_credit', 'Credit', 'center')}
                  {sortBtn('supplemental_credit', 'Supplemental', 'center')}
                  {sortBtn('corrections', 'Corrections', 'center')}
                  {sortBtn('used', 'Used', 'center')}
                  {sortBtn('reserved', 'Reserved', 'center')}
                  {sortBtn('closing', 'Closing', 'center')}
                </> : <>
                  {sortBtn('standard_credit', 'Credits', 'center')}
                  {sortBtn('supplemental_credit', 'Supplemental', 'center')}
                  {sortBtn('corrections', 'Corrections', 'center')}
                  {sortBtn('used', 'Used', 'center')}
                  {sortBtn('reserved', 'Reserved', 'center')}
                  {sortBtn('closing_before_expiry', 'Closing (before expiry)', 'center')}
                  {sortBtn('expired', 'Expired', 'center')}
                  {sortBtn('carry_to_next_year', 'Carry to next year', 'center')}
                </>}
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr><td colSpan="9" className="text-center py-10 text-slate-500"><Loader2 className="w-4 h-4 animate-spin inline mr-2" />Loading…</td></tr>
              ) : pageRows.length === 0 ? (
                <tr><td colSpan="9" className="text-center py-10 text-slate-500" data-testid="pl-empty">No employees for this period</td></tr>
              ) : pageRows.map((r) => (
                <tr key={r.employee_id} className="cursor-pointer hover:bg-slate-50" onClick={() => openDetail(r)}
                  data-testid={`pl-row-${r.employee_id}`}>
                  <td className="text-left">
                    <span className="font-medium text-slate-800">{r.emp_name}</span>
                    <span className="block text-[11px] text-slate-400">{r.emp_code}{r.employee_status && r.employee_status !== 'Active' ? ` · ${r.employee_status}` : ''}</span>
                  </td>
                  <td className="text-left text-slate-600">{r.team || '—'}</td>
                  {monthNum ? <>
                    <td className="text-center">{num(r.opening)}</td>
                    <td className="text-center text-emerald-700">{num(r.standard_credit)}</td>
                    <td className="text-center text-emerald-700">{num(r.supplemental_credit)}</td>
                    <td className="text-center">{num(r.corrections)}</td>
                    <td className="text-center text-red-600">{num(r.used)}</td>
                    <td className="text-center text-amber-600">{num(r.reserved)}</td>
                    <td className="text-center font-semibold">{num(r.closing)}</td>
                  </> : <>
                    <td className="text-center text-emerald-700">{num(r.standard_credit)}</td>
                    <td className="text-center text-emerald-700">{num(r.supplemental_credit)}</td>
                    <td className="text-center">{num(r.corrections)}</td>
                    <td className="text-center text-red-600">{num(r.used)}</td>
                    <td className="text-center text-amber-600">{num(r.reserved)}</td>
                    <td className="text-center font-semibold">{num(r.closing_before_expiry)}</td>
                    <td className="text-center text-slate-500">{num(r.expired)}</td>
                    <td className="text-center">{num(r.carry_to_next_year)}</td>
                  </>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {pages > 1 && (
          <div className="px-4 py-3 border-t border-slate-100 flex items-center justify-between">
            <span className="text-xs text-slate-500">Page {page} of {pages}</span>
            <div className="flex gap-2">
              <Button size="sm" variant="outline" className="rounded-lg" disabled={page === 1} onClick={() => setPage((p) => p - 1)} data-testid="pl-prev-page">Previous</Button>
              <Button size="sm" variant="outline" className="rounded-lg" disabled={page === pages} onClick={() => setPage((p) => p + 1)} data-testid="pl-next-page">Next</Button>
            </div>
          </div>
        )}
      </div>

      {/* ---- Employee balances + read-only history (Section 13/15) ---- */}
      <PaidLeaveBalancesPanel year={year} />

      {/* ---- Monthly generation history (read-only) ---- */}
      <PaidLeaveGenerationHistory year={year} />

      {/* ---- Generate ---- */}
      <Dialog open={generateOpen} onOpenChange={(o) => { if (!busy) setGenerateOpen(o); }}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-xl" data-testid="pl-generate-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Sparkles className="w-5 h-5 text-[#063c88]" /> Generate Paid Leave — {periodLabel}</DialogTitle>
            <DialogDescription>Credits the standard +1 day to every eligible employee who has not already received this month's credit.</DialogDescription>
          </DialogHeader>
          {generateResult ? (
            <div className="space-y-2 text-sm" data-testid="pl-generate-result">
              <p className="font-medium text-emerald-700">{generateResult.message}</p>
              <ul className="text-xs text-slate-600 space-y-1">
                <li>Credited: <strong>{generateResult.credited}</strong></li>
                <li>Already credited: <strong>{generateResult.already_credited}</strong></li>
                <li>Ineligible: <strong>{generateResult.ineligible}</strong></li>
                <li>Failed / unresolved: <strong>{generateResult.failed}</strong></li>
              </ul>
              {(generateResult.ineligible_rows || []).length > 0 && (
                <div className="max-h-40 overflow-auto rounded-lg border border-slate-200 p-2 text-[11px] text-slate-600">
                  {generateResult.ineligible_rows.map((r, i) => <div key={i}>{r.emp_name} — {r.reason}</div>)}
                </div>
              )}
              <p className="text-xs text-slate-500">The month is now open for corrections. Freeze it when the corrections are complete.</p>
            </div>
          ) : (
            <p className="text-sm text-slate-600 py-1">
              {period?.eligible_count ?? 0} eligible employee(s), {period?.missing_credit_count ?? 0} awaiting credit.
              An employee who already received this month's credit is never credited twice, even if this runs again.
            </p>
          )}
          <DialogFooter>
            <Button variant="outline" className="rounded-lg" onClick={() => setGenerateOpen(false)} disabled={!!busy}>Close</Button>
            {!generateResult && (
              <Button onClick={doGenerate} disabled={!!busy} className="bg-[#063c88] hover:bg-[#052d66] text-white rounded-lg" data-testid="pl-generate-confirm">
                {busy === 'Generating' ? <><Loader2 className="w-4 h-4 mr-2 animate-spin" />Generating…</> : 'Generate'}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ---- Corrections ---- */}
      <Dialog open={correctionOpen} onOpenChange={(o) => { if (!busy) setCorrectionOpen(o); }}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-3xl" data-testid="pl-correction-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Upload className="w-5 h-5 text-[#063c88]" /> Upload Corrections — {periodLabel}</DialogTitle>
            <DialogDescription>
              Download this month's workbook, change only the <strong>Available Paid Leave</strong> column to the intended balance, then upload it here. The difference is recorded as an audited adjustment.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-1">
            <Input type="file" accept=".xlsx" data-testid="pl-correction-file"
              onChange={(e) => { const f = e.target.files?.[0] || null; setFile(f); setPreview(null); if (f) doPreview(f); }}
              className="rounded-lg cursor-pointer" />
            {busy === 'Validating' && <p className="text-xs text-[#063c88] flex items-center gap-2"><Loader2 className="w-3.5 h-3.5 animate-spin" /> Validating the workbook…</p>}
            {preview && (
              <div className="space-y-2" data-testid="pl-correction-preview">
                <div className="flex flex-wrap gap-2 text-[11px]">
                  <Badge className="bg-slate-100 text-slate-700 border-slate-200">Rows {preview.total_rows}</Badge>
                  <Badge className="bg-emerald-50 text-emerald-700 border-emerald-200">Changed {preview.changes?.length || 0}</Badge>
                  <Badge className="bg-slate-50 text-slate-600 border-slate-200">Unchanged {preview.unchanged || 0}</Badge>
                  {preview.errors?.length > 0 && <Badge className="bg-red-50 text-red-700 border-red-200">Errors {preview.errors.length}</Badge>}
                  {preview.stale && <Badge className="bg-amber-50 text-amber-800 border-amber-200">Out of date</Badge>}
                  {preview.already_applied && <Badge className="bg-blue-50 text-blue-700 border-blue-200">Already applied</Badge>}
                </div>
                {preview.stale && <p className="text-xs text-amber-700">Paid leave changed after this file was downloaded. Download a fresh export and re-apply your corrections.</p>}
                {preview.already_applied && <p className="text-xs text-blue-700">This exact file was already applied — uploading it again changes nothing.</p>}
                {preview.errors?.length > 0 && (
                  <div className="max-h-40 overflow-auto rounded-lg border border-red-200 bg-red-50 p-2 space-y-1" data-testid="pl-correction-errors">
                    {preview.errors.map((er, i) => <div key={i} className="text-[11px] text-red-700"><span className="font-mono">Row {er.row}</span> · {er.employee_id || '—'} · {er.reason}</div>)}
                  </div>
                )}
                {preview.changes?.length > 0 && (
                  <div className="max-h-56 overflow-auto rounded-lg border border-slate-200">
                    <table className="w-full text-[12px]">
                      <thead className="bg-slate-50 text-slate-500 sticky top-0"><tr>
                        <th className="text-left px-3 py-1.5">Employee</th><th className="px-3 py-1.5">Current</th><th className="px-3 py-1.5">Target</th><th className="px-3 py-1.5">Adjustment</th>
                      </tr></thead>
                      <tbody>
                        {preview.changes.map((c) => (
                          <tr key={c.employee_id} className="border-t border-slate-100" data-testid={`pl-change-${c.employee_id}`}>
                            <td className="px-3 py-1.5 text-slate-800">{c.emp_name}</td>
                            <td className="px-3 py-1.5 text-center">{num(c.old_value)}</td>
                            <td className="px-3 py-1.5 text-center font-semibold">{num(c.new_value)}</td>
                            <td className={`px-3 py-1.5 text-center ${c.delta >= 0 ? 'text-emerald-600' : 'text-red-600'}`}>{c.delta >= 0 ? '+' : ''}{num(c.delta)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <div>
                  <Label className="text-xs text-slate-600 mb-1 block">Correction reason (required)</Label>
                  <Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2}
                    placeholder="Why is this correction needed?" className="rounded-lg" data-testid="pl-correction-reason" />
                </div>
              </div>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" className="rounded-lg" onClick={() => setCorrectionOpen(false)} disabled={!!busy}>Close</Button>
            <Button onClick={doApply} className="bg-[#063c88] hover:bg-[#052d66] text-white rounded-lg"
              disabled={!!busy || !preview || !preview.valid || !(preview.changes || []).length || !reason.trim()}
              data-testid="pl-correction-apply">
              {busy === 'Applying' ? <><Loader2 className="w-4 h-4 mr-2 animate-spin" />Applying…</> : 'Confirm Corrections'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ---- Credit newly confirmed ---- */}
      <Dialog open={newlyOpen} onOpenChange={(o) => { if (!busy) setNewlyOpen(o); }}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-2xl" data-testid="pl-newly-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><UserPlus className="w-5 h-5 text-[#063c88]" /> Credit Newly Confirmed Employees — {periodLabel}</DialogTitle>
            <DialogDescription>Issues the same standard +1 day to employees confirmed after the monthly run. Employees already credited are untouched and the month's state is unchanged.</DialogDescription>
          </DialogHeader>
          <div className="max-h-[50vh] overflow-auto rounded-lg border border-slate-200">
            <table className="w-full text-[12.5px]">
              <thead className="bg-slate-50 text-slate-500 sticky top-0"><tr>
                <th className="text-left px-3 py-2">Employee ID</th><th className="text-left px-3 py-2">Name</th>
                <th className="text-left px-3 py-2">Confirmation Date</th><th className="text-left px-3 py-2">Evidence</th>
              </tr></thead>
              <tbody>
                {(newly?.employees || []).map((e) => (
                  <tr key={e.employee_id} className="border-t border-slate-100" data-testid={`pl-newly-${e.employee_id}`}>
                    <td className="px-3 py-2 text-slate-500">{e.emp_code}</td>
                    <td className="px-3 py-2 text-slate-800">{e.emp_name}</td>
                    <td className="px-3 py-2 text-slate-600">{e.confirmation_date ? formatDate(e.confirmation_date) : '—'}</td>
                    <td className="px-3 py-2 text-slate-500 text-[11px]">{e.month_eligibility} · standard award: {e.award_lookup}</td>
                  </tr>
                ))}
                {newly && newly.employees.length === 0 && <tr><td colSpan="4" className="px-3 py-6 text-center text-slate-400">No employee is awaiting this month's credit.</td></tr>}
                {!newly && <tr><td colSpan="4" className="px-3 py-6 text-center text-slate-400"><Loader2 className="w-4 h-4 animate-spin inline mr-2" />Checking…</td></tr>}
              </tbody>
            </table>
          </div>
          {newly?.review_count > 0 && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 space-y-1" data-testid="pl-newly-review">
              <p className="text-[12.5px] font-semibold text-amber-800">
                {newly.review_count} employee(s) need review and are NOT credited by this action
              </p>
              {newly.needs_review.slice(0, 8).map((e) => (
                <p key={e.employee_id} className="text-[11px] text-amber-700" data-testid={`pl-review-${e.employee_id}`}>
                  {e.emp_name} ({e.emp_code}) · confirmed {e.confirmation_date ? formatDate(e.confirmation_date) : '—'} · {e.reason}
                </p>
              ))}
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" className="rounded-lg" onClick={() => setNewlyOpen(false)} disabled={!!busy}>Close</Button>
            <Button onClick={doCreditNewly} disabled={!!busy || !newly?.count}
              className="bg-[#063c88] hover:bg-[#052d66] text-white rounded-lg" data-testid="pl-newly-confirm">
              {busy === 'Crediting' ? <><Loader2 className="w-4 h-4 mr-2 animate-spin" />Crediting…</> : `Credit ${newly?.count || 0} employee(s)`}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ---- Freeze ---- */}
      <Dialog open={freezeOpen} onOpenChange={(o) => { if (!busy) setFreezeOpen(o); }}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-xl" data-testid="pl-freeze-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Lock className="w-5 h-5 text-amber-600" /> Freeze {periodLabel}</DialogTitle>
            <DialogDescription>Review before locking this month.</DialogDescription>
          </DialogHeader>
          <ul className="text-sm text-slate-700 space-y-1.5 py-1" data-testid="pl-freeze-review">
            <li>Generation status: <strong>{period?.state_label}</strong>{period?.generation ? ` — credited ${period.generation.credited ?? 0}` : ''}</li>
            <li>Corrections applied: <strong>{(period?.corrections || []).length}</strong></li>
            <li>Newly eligible employees awaiting credit: <strong>{period?.missing_credit_count ?? 0}</strong></li>
          </ul>
          <p className="text-xs text-slate-500">{FROZEN_NOTE}</p>
          <DialogFooter>
            <Button variant="outline" className="rounded-lg" onClick={() => setFreezeOpen(false)} disabled={!!busy}>Cancel</Button>
            <Button onClick={doFreeze} disabled={!!busy} className="bg-amber-600 hover:bg-amber-700 text-white rounded-lg" data-testid="pl-freeze-confirm">
              {busy === 'Freezing' ? <><Loader2 className="w-4 h-4 mr-2 animate-spin" />Freezing…</> : 'Freeze Month'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ---- History ---- */}
      <Dialog open={historyOpen} onOpenChange={setHistoryOpen}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-4xl" data-testid="pl-history-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><History className="w-5 h-5 text-[#063c88]" /> Paid Leave History — {periodLabel}</DialogTitle>
            <DialogDescription>Every recorded balance change for the selected period.</DialogDescription>
          </DialogHeader>
          <div className="max-h-[60vh] overflow-auto">
            <table className="table-premium w-full text-sm">
              <thead><tr><th className="text-left">Employee</th><th>Action</th><th>Prev</th><th>New</th><th>Change</th><th>By</th><th>When</th></tr></thead>
              <tbody>
                {history.length === 0 ? <tr><td colSpan="7" className="text-center py-8 text-slate-500">No history for this period</td></tr> :
                  history.map((h) => (
                    <tr key={h.id}>
                      <td className="text-left font-medium text-slate-800">{h.emp_name}</td>
                      <td><Badge className="bg-slate-100 text-slate-700 border-slate-200 text-[10px]">{h.action_type}</Badge></td>
                      <td className="text-center">{num(h.previous_balance)}</td>
                      <td className="text-center font-semibold">{num(h.new_balance)}</td>
                      <td className={`text-center ${h.change_amount >= 0 ? 'text-emerald-600' : 'text-red-600'}`}>{h.change_amount >= 0 ? '+' : ''}{num(h.change_amount)}</td>
                      <td className="text-center text-slate-500">{h.changed_by_name || '—'}</td>
                      <td className="text-center text-slate-500 whitespace-nowrap">{h.changed_at ? formatDate(h.changed_at.split('T')[0]) : '—'}</td>
                    </tr>
                  ))}
              </tbody>
            </table>
          </div>
          <DialogFooter><Button variant="outline" className="rounded-lg" onClick={() => setHistoryOpen(false)}>Close</Button></DialogFooter>
        </DialogContent>
      </Dialog>

      {/* ---- Employee detail ---- */}
      <Dialog open={!!detail} onOpenChange={(o) => { if (!o) setDetail(null); }}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-3xl" data-testid="pl-detail-dialog">
          <DialogHeader>
            <DialogTitle>{detail?.row?.emp_name} — {periodLabel}</DialogTitle>
            <DialogDescription>Transactions behind the selected period's balance.</DialogDescription>
          </DialogHeader>
          {detail?.row && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[12px]" data-testid="pl-detail-summary">
              {(monthNum
                ? [['Opening', detail.row.opening], ['Credit', detail.row.standard_credit], ['Supplemental', detail.row.supplemental_credit],
                   ['Corrections', detail.row.corrections], ['Used', detail.row.used], ['Reserved (pending)', detail.row.reserved],
                   ['Returns', detail.row.returns], ['Closing', detail.row.closing]]
                : [['Credits', detail.row.standard_credit], ['Supplemental', detail.row.supplemental_credit], ['Corrections', detail.row.corrections],
                   ['Used', detail.row.used], ['Reserved', detail.row.reserved], ['Closing before expiry', detail.row.closing_before_expiry],
                   ['Expired', detail.row.expired], ['Carry to next year', detail.row.carry_to_next_year]]
              ).map(([label, value]) => (
                <div key={label} className="rounded-lg border border-slate-200 bg-white px-3 py-2">
                  <p className="text-slate-500">{label}</p>
                  <p className="font-semibold text-slate-800">{num(value)}</p>
                </div>
              ))}
            </div>
          )}
          <div className="max-h-[45vh] overflow-auto rounded-lg border border-slate-200 mt-2">
            <table className="w-full text-[12px]">
              <thead className="bg-slate-50 text-slate-500 sticky top-0"><tr>
                <th className="text-left px-3 py-1.5">When</th><th className="text-left px-3 py-1.5">Action</th>
                <th className="px-3 py-1.5">Change</th><th className="px-3 py-1.5">Balance</th><th className="text-left px-3 py-1.5">Note</th>
              </tr></thead>
              <tbody>
                {(detail?.rows || []).map((h) => (
                  <tr key={h.id} className="border-t border-slate-100">
                    <td className="px-3 py-1.5 text-slate-500 whitespace-nowrap">{h.changed_at ? formatDate(h.changed_at.split('T')[0]) : '—'}</td>
                    <td className="px-3 py-1.5">{h.action_type}</td>
                    <td className={`px-3 py-1.5 text-center ${h.change_amount >= 0 ? 'text-emerald-600' : 'text-red-600'}`}>{h.change_amount >= 0 ? '+' : ''}{num(h.change_amount)}</td>
                    <td className="px-3 py-1.5 text-center font-semibold">{num(h.new_balance)}</td>
                    <td className="px-3 py-1.5 text-slate-500">{h.note || '—'}</td>
                  </tr>
                ))}
                {detail && !detail.rows && <tr><td colSpan="5" className="px-3 py-6 text-center text-slate-400"><Loader2 className="w-4 h-4 animate-spin inline mr-2" />Loading…</td></tr>}
                {detail?.rows?.length === 0 && <tr><td colSpan="5" className="px-3 py-6 text-center text-slate-400">No recorded transactions. History is unavailable for this employee before the first recorded event.</td></tr>}
              </tbody>
            </table>
          </div>
          <DialogFooter><Button variant="outline" className="rounded-lg" onClick={() => setDetail(null)}>Close</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
};

const FROZEN_NOTE = 'Corrections frozen — monthly generation and correction uploads are locked. Newly confirmed eligible employees may still receive their standard monthly credit. Normal leave processing continues.';

export default PaidLeaveManagement;
