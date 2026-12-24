import { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Download, Search, Loader2, Eye, AlertTriangle, History } from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Badge } from './ui/badge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle,
} from './ui/dialog';
import { SortableTh } from './useTableSort';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const money = (v) => (v === null || v === undefined ? '—'
  : `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);

const Row = ({ label, value, testId }) => (
  <div className="flex items-start gap-3 py-1">
    <span className="text-xs text-slate-500 w-52 shrink-0">{label}</span>
    <span className="text-sm text-slate-800" data-testid={testId}>{value ?? '—'}</span>
  </div>
);

export const VariablePayTab = ({ month, authHeaders }) => {
  const [data, setData] = useState({ rows: [], total: 0, pages: 1, summary: {}, teams: [] });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [team, setTeam] = useState('All');
  const [status, setStatus] = useState('All');
  const [page, setPage] = useState(1);
  const [limit, setLimit] = useState(25);
  const [sortBy, setSortBy] = useState('full_name');
  const [sortDir, setSortDir] = useState('asc');
  const [detail, setDetail] = useState(null);
  const [preview, setPreview] = useState(null);
  const [applying, setApplying] = useState(false);

  const toggleSort = (field) => {
    setSortDir((prev) => (sortBy === field && prev === 'asc' ? 'desc' : 'asc'));
    setSortBy(field);
    setPage(1);
  };

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError('');
      const r = await axios.get(`${API}/brsf/v2/variable-pay`, {
        headers: authHeaders,
        params: { month, search, team, status, page, limit, sort_by: sortBy, sort_dir: sortDir },
      });
      setData(r.data);
    } catch (e) {
      setError(e?.response?.data?.detail || 'Could not load variable pay');
    } finally {
      setLoading(false);
    }
  }, [month, search, team, status, page, limit, sortBy, sortDir, authHeaders]);
  useEffect(() => { load(); }, [load]);

  const openDetail = async (row) => {
    try {
      const r = await axios.get(`${API}/brsf/v2/variable-pay/${row.employee_id}`,
        { headers: authHeaders, params: { month } });
      setDetail(r.data);
    } catch (e) { toast.error(e?.response?.data?.detail || 'Could not load details'); }
  };

  const openPreview = async () => {
    try {
      const r = await axios.get(`${API}/brsf/v2/historical-preview`, { headers: authHeaders, params: { month } });
      setPreview(r.data);
    } catch (e) { toast.error(e?.response?.data?.detail || 'Preview unavailable'); }
  };

  const download = async () => {
    try {
      const r = await axios.get(`${API}/brsf/v2/variable-pay/export/xlsx`, {
        headers: authHeaders, params: { month, search, team, status }, responseType: 'blob',
      });
      const url = window.URL.createObjectURL(new Blob([r.data]));
      const a = document.createElement('a');
      a.href = url; a.download = `star-reward-v2-variable-pay-${month}.xlsx`;
      document.body.appendChild(a); a.click(); a.remove(); window.URL.revokeObjectURL(url);
      toast.success('Excel downloaded');
    } catch { toast.error('Download failed'); }
  };

  const applyHistorical = async () => {
    if (!window.confirm(`Record the proposed V2 results for ${preview.month}? Existing V1 records stay unchanged.`)) return;
    setApplying(true);
    try {
      const r = await axios.post(`${API}/brsf/v2/historical/apply`, {
        month: preview.month, preview_token: preview.preview_token, confirm: true,
      }, { headers: authHeaders });
      toast.success(r.data.message);
      setPreview(null);
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || 'Could not apply the V2 results'); }
    setApplying(false);
  };

  const s = data.summary || {};
  if (error) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-8 text-center" data-testid="variable-pay-notice">
        <AlertTriangle className="w-6 h-6 text-amber-500 mx-auto mb-2" />
        <p className="text-sm text-slate-700">{error}</p>
      </div>
    );
  }

  return (
    <div className="space-y-4" data-testid="variable-pay-tab">
      <div className="flex flex-wrap items-center gap-2 justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <Input className="pl-9 w-56" placeholder="Search employee"
              value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              data-testid="vp-search-input" />
          </div>
          <Select value={team} onValueChange={(v) => { setTeam(v); setPage(1); }}>
            <SelectTrigger className="w-44" data-testid="vp-team-filter"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="All">All Teams</SelectItem>
              {(data.teams || []).map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}
            </SelectContent>
          </Select>
          <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1); }}>
            <SelectTrigger className="w-40" data-testid="vp-status-filter"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="All">All Status</SelectItem>
              <SelectItem value="Active">Active</SelectItem>
              <SelectItem value="Inactive">Inactive</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="outline" data-testid="vp-summary">
            {s.eligible || 0} eligible · {s.pending_salary || 0} pending salary · {money(s.total_reward)}
          </Badge>
          {data.top_team && <Badge variant="outline" data-testid="vp-top-team">Top team: {data.top_team}</Badge>}
          <Button variant="outline" size="sm" onClick={openPreview} data-testid="vp-preview-btn">
            <History className="w-4 h-4 mr-1" /> Historical Preview
          </Button>
          <Button variant="outline" size="sm" onClick={download} data-testid="vp-export-btn">
            <Download className="w-4 h-4 mr-1" /> Export Excel
          </Button>
        </div>
      </div>

      {s.monetary_approval_blocked && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-800"
          data-testid="vp-blocked-note">
          Monetary approval is blocked for {s.pending_salary} employee(s) with Pending Salary Configuration.
          Stars, ratings and recognition are still calculated for everyone.
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200 overflow-x-auto">
        <Table data-testid="variable-pay-table">
          <TableHeader>
            <TableRow>
              <TableHead className="w-16">Actions</TableHead>
              <SortableTh field="custom_employee_id" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Employee ID</SortableTh>
              <SortableTh field="full_name" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Name</SortableTh>
              <SortableTh field="team" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Team</SortableTh>
              <SortableTh field="W" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>W</SortableTh>
              <SortableTh field="score" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Score (S)</SortableTh>
              <SortableTh field="rating" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Rating</SortableTh>
              <TableHead>Level</TableHead>
              <SortableTh field="extra_days" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Extra Days (E)</SortableTh>
              <SortableTh field="cap" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>20% Cap</SortableTh>
              <SortableTh field="payout_percent" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Payout %</SortableTh>
              <SortableTh field="reward_amount" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Reward</SortableTh>
              <SortableTh field="individual_recognition" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Recognition</SortableTh>
              <TableHead>Status</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading && <TableRow><TableCell colSpan={14} className="text-center py-8"><Loader2 className="w-4 h-4 animate-spin inline" /></TableCell></TableRow>}
            {!loading && data.rows.length === 0 && (
              <TableRow><TableCell colSpan={14} className="text-center py-8 text-sm text-slate-500">No eligible employees for this month</TableCell></TableRow>
            )}
            {!loading && data.rows.map((r) => (
              <TableRow key={r.employee_id} data-testid={`vp-row-${r.custom_employee_id}`}>
                <TableCell>
                  <Button variant="ghost" size="sm" title="Details" onClick={() => openDetail(r)}
                    data-testid={`vp-view-${r.custom_employee_id}`}>
                    <Eye className="w-4 h-4" />
                  </Button>
                </TableCell>
                <TableCell className="font-medium">{r.custom_employee_id}</TableCell>
                <TableCell>{r.full_name}</TableCell>
                <TableCell className="text-sm text-slate-600">{r.team || '—'}</TableCell>
                <TableCell>{r.W}</TableCell>
                <TableCell className="font-semibold">{r.score}</TableCell>
                <TableCell>{r.rating}</TableCell>
                <TableCell className="text-sm text-slate-600">{r.level}</TableCell>
                <TableCell>{r.extra_days}</TableCell>
                <TableCell>{r.cap === null ? '—' : `₹${Number(r.cap).toLocaleString('en-IN')}`}</TableCell>
                <TableCell>{r.payout_percent}%</TableCell>
                <TableCell>{money(r.reward_amount)}</TableCell>
                <TableCell>{r.individual_recognition}</TableCell>
                <TableCell>
                  <Badge className={r.configuration_status === 'Configured'
                    ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                    : 'bg-amber-50 text-amber-700 border border-amber-200'}>
                    {r.configuration_status}
                  </Badge>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      <div className="flex items-center justify-between text-sm text-slate-600">
        <div className="flex items-center gap-2">
          Rows per page
          <Select value={String(limit)} onValueChange={(v) => { setLimit(Number(v)); setPage(1); }}>
            <SelectTrigger className="w-20 h-8" data-testid="vp-page-size"><SelectValue /></SelectTrigger>
            <SelectContent>{[10, 25, 50, 100].map((n) => <SelectItem key={n} value={String(n)}>{n}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        <div className="flex items-center gap-2">
          <span>Page {data.page || 1} of {data.pages || 1} · {data.total || 0} employees</span>
          <Button variant="outline" size="sm" disabled={(data.page || 1) <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))} data-testid="vp-prev-page">Previous</Button>
          <Button variant="outline" size="sm" disabled={(data.page || 1) >= (data.pages || 1)}
            onClick={() => setPage((p) => p + 1)} data-testid="vp-next-page">Next</Button>
        </div>
      </div>

      <Dialog open={!!detail} onOpenChange={(o) => !o && setDetail(null)}>
        <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto" data-testid="vp-detail-dialog">
          <DialogHeader>
            <DialogTitle>{detail?.employee?.full_name} — Variable Pay ({detail?.month})</DialogTitle>
            <DialogDescription>Framework {detail?.version} · {detail?.W} review week(s)</DialogDescription>
          </DialogHeader>
          {detail && (
            <div className="space-y-4 text-sm">
              <div className="grid md:grid-cols-2 gap-4">
                <div className="rounded-xl border border-slate-200 p-3">
                  <Row label="Employee ID / Team" value={`${detail.employee.custom_employee_id || detail.employee.emp_id} · ${detail.employee.team || '—'}`} testId="vp-detail-identity" />
                  <Row label="Confirmation Date" value={detail.employee.confirmation_date} />
                  <Row label="Week ranges" value={detail.weeks.map((w) => `W${w.week} ${w.start}→${w.end}`).join(', ')} />
                  <Row label="Full Attendance" value={`+${detail.attendance_star}`} />
                  <Row label="Learning (weeks → payable)" value={`${detail.learning_weeks} → +${detail.breakdown.payable_learning}`} />
                  <Row label="Performance (weeks → payable)" value={`${detail.performance_weeks} → +${detail.breakdown.payable_performance}`} />
                  <Row label="Innovation / Ownership" value={`+${detail.innovation} / +${detail.ownership}`} />
                  <Row label="Research R → N → payable" value={`${detail.R} → ${detail.breakdown.N} → +${detail.breakdown.payable_research}`} />
                  <Row label="Extra Effort (E → payable)" value={`${detail.extra_days} → +${detail.breakdown.payable_extra_effort}`} testId="vp-detail-extra" />
                  <Row label="Groups (Attendance / Learning)" value={`${detail.breakdown.attendance_group} / ${detail.breakdown.learning_group}`} />
                  <Row label="Deductions" value={detail.deduction_total} />
                  <Row label="Final Score (S)" value={detail.score} testId="vp-detail-score" />
                  <Row label="Rating / Level" value={`${detail.rating} · ${detail.level}`} />
                </div>
                <div className="rounded-xl border border-slate-200 p-3">
                  <Row label="Eligible Gross" value={detail.money.eligible_gross === null ? 'Pending Salary Configuration' : money(detail.money.eligible_gross)} testId="vp-detail-gross" />
                  <Row label="Salary Effective Month" value={detail.money.salary_effective_month} />
                  <Row label="Employment Adjustment" value={detail.money.employment_adjustment || 'Full month'} />
                  <Row label="Applicable Basis" value={money(detail.money.applicable_basis)} />
                  <Row label="20% Cap" value={detail.money.cap === null ? '—' : `₹${Number(detail.money.cap).toLocaleString('en-IN')}`} />
                  <Row label="Payout Rate" value={`${detail.money.payout_percent}%`} />
                  <Row label="Reward Amount" value={money(detail.money.reward_amount)} testId="vp-detail-amount" />
                  <Row label="Learning Share (70%)" value={money(detail.money.learning_share)} />
                  <Row label="Attendance Share (30%)" value={money(detail.money.attendance_share)} />
                  <Row label="Individual Recognition" value={detail.recognition.individual_recognition} />
                  <Row label="Team Contribution" value={detail.recognition.team_contribution} />
                  <Row label="Unsafe Flags" value={detail.unsafe_flags.join(', ') || 'None'} />
                  <Row label="Counted Late Dates" value={detail.late_dates} />
                  <Row label="Status" value={`${detail.money.configuration_status}${detail.finalized ? ' · Finalized' : ''}`} />
                </div>
              </div>
              {detail.fallback_reason && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800" data-testid="vp-fallback-note">
                  {detail.fallback_reason}
                </div>
              )}
              {detail.review_flags.length > 0 && (
                <div className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-700" data-testid="vp-review-flags">
                  <strong>Review:</strong> {detail.review_flags.join(' · ')}
                </div>
              )}
              <div>
                <h4 className="font-semibold text-slate-800 mb-1 text-sm">Weekly Research Engagement</h4>
                <Table>
                  <TableHeader><TableRow>
                    <TableHead>Week</TableHead><TableHead>Range</TableHead><TableHead>Valid Days</TableHead>
                    <TableHead>Average</TableHead><TableHead>Award</TableHead><TableHead>Source</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>
                    {detail.research_weekly.map((w) => (
                      <TableRow key={w.week}>
                        <TableCell className="text-xs">W{w.week}</TableCell>
                        <TableCell className="text-xs">{w.start} → {w.end}</TableCell>
                        <TableCell className="text-xs">{w.eligible_days ?? 0}</TableCell>
                        <TableCell className="text-xs">{w.avg_hhmm || (w.avg_minutes != null ? `${Math.floor(w.avg_minutes / 60)}h ${Math.round(w.avg_minutes % 60)}m` : 'No valid record')}</TableCell>
                        <TableCell className="text-xs">+{w.award}</TableCell>
                        <TableCell className="text-xs capitalize">{w.source}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              {(detail.leave_findings?.n01 || []).length > 0 && (
                <div>
                  <h4 className="font-semibold text-slate-800 mb-1 text-sm">Leave Evidence (V2 timing &amp; validity)</h4>
                  <Table>
                    <TableHeader><TableRow>
                      <TableHead>Date</TableHead><TableHead>Type / Split</TableHead><TableHead>Applied (IST)</TableHead>
                      <TableHead>Leave Validity</TableHead><TableHead>Outcome</TableHead><TableHead>Reason</TableHead>
                    </TableRow></TableHeader>
                    <TableBody>
                      {detail.leave_findings.n01.map((f) => (
                        <TableRow key={f.key} data-testid={`vp-leave-${f.leave_id}`}>
                          <TableCell className="text-xs">{f.date}</TableCell>
                          <TableCell className="text-xs">{f.leave_type} · {f.split}</TableCell>
                          <TableCell className="text-xs">{f.applied_at ? f.applied_at.replace('T', ' ').slice(0, 16) : 'No record'}</TableCell>
                          <TableCell className="text-xs capitalize">{f.leave_validity || 'Not set'}</TableCell>
                          <TableCell className="text-xs font-semibold">{f.value === 0 ? (f.exemption ? 'Exempt' : 'No deduction') : f.value}</TableCell>
                          <TableCell className="text-xs text-slate-600">{f.reason}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
              <div>
                <h4 className="font-semibold text-slate-800 mb-1 text-sm">Deductions</h4>
                <Table>
                  <TableHeader><TableRow>
                    <TableHead>Code</TableHead><TableHead>Criteria</TableHead><TableHead>Events</TableHead>
                    <TableHead>Applied</TableHead><TableHead>Flag</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>
                    {detail.deductions.map((d) => (
                      <TableRow key={d.code}>
                        <TableCell className="text-xs font-mono">{d.code}</TableCell>
                        <TableCell className="text-xs">{d.name}</TableCell>
                        <TableCell className="text-xs">{d.events}</TableCell>
                        <TableCell className="text-xs">{d.value}</TableCell>
                        <TableCell className="text-xs">{d.flag ? 'Unsafe Flag' : '—'}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={!!preview} onOpenChange={(o) => !o && setPreview(null)}>
        <DialogContent className="max-w-6xl max-h-[85vh] overflow-y-auto" data-testid="vp-preview-dialog">
          <DialogHeader>
            <DialogTitle>Historical Preview — {preview?.month}</DialogTitle>
            <DialogDescription>{preview?.note}</DialogDescription>
          </DialogHeader>
          {preview && (
            <>
              <div className="flex flex-wrap gap-2 text-xs">
                {Object.entries(preview.counts || {}).map(([k, v]) => (
                  <Badge key={k} variant="outline" data-testid={`preview-count-${k}`}>{k}: {v}</Badge>
                ))}
                <Badge variant="outline">read-only</Badge>
              </div>
              <Table>
                <TableHeader><TableRow>
                  <TableHead>Employee</TableHead><TableHead>Team</TableHead><TableHead>W</TableHead>
                  <TableHead>V1 Total</TableHead><TableHead>V2 Score</TableHead><TableHead>Rating</TableHead>
                  <TableHead>Learning</TableHead><TableHead>Performance</TableHead>
                  <TableHead>R→N→Pay</TableHead><TableHead>Cap</TableHead><TableHead>Reward</TableHead>
                  <TableHead>Protected</TableHead><TableHead>Review</TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {preview.rows.map((r) => (
                    <TableRow key={r.employee_id} data-testid={`preview-row-${r.custom_employee_id}`}>
                      <TableCell className="text-xs">{r.custom_employee_id} · {r.full_name}</TableCell>
                      <TableCell className="text-xs">{r.team || '—'}</TableCell>
                      <TableCell className="text-xs">{r.W}</TableCell>
                      <TableCell className="text-xs">{r.old_total ?? 'Not calculated'}</TableCell>
                      <TableCell className="text-xs font-semibold">{r.new_score}</TableCell>
                      <TableCell className="text-xs">{r.new_rating} · {r.new_level}</TableCell>
                      <TableCell className="text-xs">{r.learning_weeks} → {r.payable_learning}</TableCell>
                      <TableCell className="text-xs">{r.performance_weeks} → {r.payable_performance}</TableCell>
                      <TableCell className="text-xs">{r.R} → {r.N} → {r.payable_research}</TableCell>
                      <TableCell className="text-xs">{r.cap == null ? '—' : `₹${Number(r.cap).toLocaleString('en-IN')}`}</TableCell>
                      <TableCell className="text-xs">{money(r.reward_amount)}</TableCell>
                      <TableCell className="text-xs">{(r.protected_overrides || []).join(', ') || '—'}</TableCell>
                      <TableCell className="text-xs">{(r.review_flags || []).length}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                <p className="text-xs text-slate-600 max-w-2xl">
                  Confirming records the proposed V2 result for this month separately. Original V1 star
                  lines, manual overrides, deletions and finalized months are never rewritten.
                </p>
                <Button size="sm" disabled={applying || preview.finalized} onClick={applyHistorical} data-testid="vp-apply-historical-btn">
                  {applying ? 'Applying…' : preview.finalized ? 'Month finalized — protected' : 'Confirm & record V2 results'}
                </Button>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default VariablePayTab;
