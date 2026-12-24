import { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Download, Upload, Pencil, History, Loader2, Search, IndianRupee } from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Badge } from './ui/badge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from './ui/table';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from './ui/dialog';
import { SortableTh } from './useTableSort';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const money = (v) => (v === null || v === undefined ? '—'
  : `₹${Number(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const whole = (v) => (v === null || v === undefined ? '—'
  : `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`);

export const GrossSalaryTab = ({ month, authHeaders }) => {
  const [data, setData] = useState({ rows: [], total: 0, pages: 1, summary: {}, teams: [] });
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState('');
  const [team, setTeam] = useState('All');
  const [status, setStatus] = useState('All');
  const [page, setPage] = useState(1);
  const [limit, setLimit] = useState(25);
  const [sortBy, setSortBy] = useState('full_name');
  const [sortDir, setSortDir] = useState('asc');
  // Sorting is applied by the backend across ALL matching records, then paginated.
  const toggleSort = (field) => {
    setSortDir((prev) => (sortBy === field && prev === 'asc' ? 'desc' : 'asc'));
    setSortBy(field);
    setPage(1);
  };
  const [editRow, setEditRow] = useState(null);
  const [form, setForm] = useState({ gross_salary: '', effective_month: '' });
  const [history, setHistory] = useState(null);
  const [preview, setPreview] = useState(null);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const r = await axios.get(`${API}/brsf/v2/salaries`, {
        headers: authHeaders,
        params: { month, search, team, status, page, limit, sort_by: sortBy, sort_dir: sortDir },
      });
      setData(r.data);
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Could not load gross salary records');
    } finally {
      setLoading(false);
    }
  }, [month, search, team, status, page, limit, sortBy, sortDir, authHeaders]);
  useEffect(() => { load(); }, [load]);

  const save = async () => {
    setBusy(true);
    try {
      await axios.post(`${API}/brsf/v2/salaries`, {
        employee_id: editRow.employee_id,
        effective_month: form.effective_month,
        gross_salary: form.gross_salary,
      }, { headers: authHeaders });
      toast.success('Gross salary saved');
      setEditRow(null);
      load();
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Could not save the salary');
    } finally { setBusy(false); }
  };

  const openHistory = async (row) => {
    try {
      const r = await axios.get(`${API}/brsf/v2/salaries/${row.employee_id}/history`, { headers: authHeaders });
      setHistory({ row, records: r.data.records || [] });
    } catch { toast.error('Could not load history'); }
  };

  const download = async () => {
    try {
      const r = await axios.get(`${API}/brsf/v2/salaries/export`, {
        headers: authHeaders, params: { month, search, team, status }, responseType: 'blob',
      });
      const url = window.URL.createObjectURL(new Blob([r.data]));
      const a = document.createElement('a');
      a.href = url; a.download = `star-reward-gross-salary-${month}.xlsx`;
      document.body.appendChild(a); a.click(); a.remove(); window.URL.revokeObjectURL(url);
      toast.success('Excel downloaded');
    } catch { toast.error('Download failed'); }
  };

  const upload = async (file) => {
    if (!file) return;
    const fd = new FormData();
    fd.append('file', file);
    setBusy(true);
    try {
      const r = await axios.post(`${API}/brsf/v2/salaries/import/preview?month=${month}`, fd,
        { headers: { ...authHeaders, 'Content-Type': 'multipart/form-data' } });
      setPreview(r.data);
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'The file could not be previewed');
    } finally { setBusy(false); }
  };

  const commit = async () => {
    setBusy(true);
    try {
      const r = await axios.post(`${API}/brsf/v2/salaries/import/commit`,
        { batch_id: preview.id }, { headers: authHeaders });
      toast.success(r.data?.message || 'Salaries updated');
      setPreview(null);
      load();
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Import failed');
    } finally { setBusy(false); }
  };

  const s = data.summary || {};
  return (
    <div className="space-y-4" data-testid="gross-salary-tab">
      <div className="flex flex-wrap items-center gap-2 justify-between">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <Input className="pl-9 w-56" placeholder="Search employee"
              value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }}
              data-testid="salary-search-input" />
          </div>
          <Select value={team} onValueChange={(v) => { setTeam(v); setPage(1); }}>
            <SelectTrigger className="w-44" data-testid="salary-team-filter"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="All">All Teams</SelectItem>
              {(data.teams || []).map((t) => <SelectItem key={t} value={t}>{t}</SelectItem>)}
            </SelectContent>
          </Select>
          <Select value={status} onValueChange={(v) => { setStatus(v); setPage(1); }}>
            <SelectTrigger className="w-40" data-testid="salary-status-filter"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value="All">All Status</SelectItem>
              <SelectItem value="Active">Active</SelectItem>
              <SelectItem value="Inactive">Inactive</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="outline" data-testid="salary-summary">
            {s.configured || 0}/{s.eligible || 0} configured · {s.pending || 0} pending
          </Badge>
          <Button variant="outline" size="sm" onClick={download} data-testid="salary-export-btn">
            <Download className="w-4 h-4 mr-1" /> Export Excel
          </Button>
          <label>
            <input type="file" accept=".xlsx" className="hidden"
              onChange={(e) => upload(e.target.files?.[0])} data-testid="salary-import-input" />
            <Button variant="outline" size="sm" asChild data-testid="salary-import-btn">
              <span><Upload className="w-4 h-4 mr-1" /> Bulk Update</span>
            </Button>
          </label>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        <Table data-testid="salary-table">
          <TableHeader>
            <TableRow>
              <TableHead className="w-24">Actions</TableHead>
              <SortableTh field="custom_employee_id" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Employee ID</SortableTh>
              <SortableTh field="full_name" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Name</SortableTh>
              <SortableTh field="department" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Department</SortableTh>
              <SortableTh field="team" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Team</SortableTh>
              <SortableTh field="confirmation_date" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Confirmation</SortableTh>
              <SortableTh field="eligible_gross" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Eligible Gross</SortableTh>
              <SortableTh field="effective_month" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Effective Month</SortableTh>
              <SortableTh field="cap" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>20% Cap</SortableTh>
              <SortableTh field="status" sortField={sortBy} sortDir={sortDir} onSort={toggleSort}>Status</SortableTh>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading && <TableRow><TableCell colSpan={10} className="text-center py-8"><Loader2 className="w-4 h-4 animate-spin inline" /></TableCell></TableRow>}
            {!loading && data.rows.length === 0 && (
              <TableRow><TableCell colSpan={10} className="text-center py-8 text-sm text-slate-500">No eligible employees for this month</TableCell></TableRow>
            )}
            {!loading && data.rows.map((r) => (
              <TableRow key={r.employee_id} data-testid={`salary-row-${r.custom_employee_id}`}>
                <TableCell className="whitespace-nowrap">
                  <Button variant="ghost" size="sm" title="Add / edit salary"
                    onClick={() => { setEditRow(r); setForm({ gross_salary: r.eligible_gross ?? '', effective_month: r.effective_month || month }); }}
                    data-testid={`salary-edit-${r.custom_employee_id}`}>
                    <Pencil className="w-4 h-4" />
                  </Button>
                  <Button variant="ghost" size="sm" title="Salary history" onClick={() => openHistory(r)}
                    data-testid={`salary-history-${r.custom_employee_id}`}>
                    <History className="w-4 h-4" />
                  </Button>
                </TableCell>
                <TableCell className="font-medium">{r.custom_employee_id}</TableCell>
                <TableCell>{r.full_name}</TableCell>
                <TableCell className="text-sm text-slate-600">{r.department}</TableCell>
                <TableCell className="text-sm text-slate-600">{r.team || '—'}</TableCell>
                <TableCell className="text-sm text-slate-600">{r.confirmation_date || '—'}</TableCell>
                <TableCell>{whole(r.eligible_gross)}</TableCell>
                <TableCell className="text-sm">{r.effective_month || '—'}</TableCell>
                <TableCell>{whole(r.cap)}</TableCell>
                <TableCell>
                  <Badge className={r.status === 'Configured'
                    ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                    : 'bg-amber-50 text-amber-700 border border-amber-200'}>
                    {r.status}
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
            <SelectTrigger className="w-20 h-8" data-testid="salary-page-size"><SelectValue /></SelectTrigger>
            <SelectContent>{[10, 25, 50, 100].map((n) => <SelectItem key={n} value={String(n)}>{n}</SelectItem>)}</SelectContent>
          </Select>
        </div>
        <div className="flex items-center gap-2">
          <span>Page {data.page || 1} of {data.pages || 1} · {data.total || 0} employees</span>
          <Button variant="outline" size="sm" disabled={(data.page || 1) <= 1}
            onClick={() => setPage((p) => Math.max(1, p - 1))} data-testid="salary-prev-page">Previous</Button>
          <Button variant="outline" size="sm" disabled={(data.page || 1) >= (data.pages || 1)}
            onClick={() => setPage((p) => p + 1)} data-testid="salary-next-page">Next</Button>
        </div>
      </div>

      <Dialog open={!!editRow} onOpenChange={(o) => !o && setEditRow(null)}>
        <DialogContent data-testid="salary-edit-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><IndianRupee className="w-4 h-4" /> Eligible Gross Salary</DialogTitle>
            <DialogDescription>{editRow?.full_name} ({editRow?.custom_employee_id}) — the 20% cap is calculated by HRMS.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-1">
            <div>
              <Label>Eligible Gross Salary (INR) *</Label>
              <Input type="number" min="0" step="0.01" value={form.gross_salary}
                onChange={(e) => setForm({ ...form, gross_salary: e.target.value })}
                data-testid="salary-gross-input" />
            </div>
            <div>
              <Label>Effective Month (YYYY-MM) *</Label>
              <Input type="month" value={form.effective_month}
                onChange={(e) => setForm({ ...form, effective_month: e.target.value })}
                data-testid="salary-effective-input" />
            </div>
            <p className="text-xs text-slate-500">
              Applies from this month until a later configuration supersedes it. A future salary is never applied backwards.
            </p>
            {form.gross_salary !== '' && Number(form.gross_salary) >= 0 && (
              <p className="text-xs text-slate-700">20% cap: <strong>{whole(Math.floor(Number(form.gross_salary) * 0.2))}</strong></p>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditRow(null)}>Cancel</Button>
            <Button onClick={save} disabled={busy} className="bg-[#063c88] hover:bg-[#04274f]" data-testid="salary-save-btn">
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Save'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!history} onOpenChange={(o) => !o && setHistory(null)}>
        <DialogContent className="max-w-2xl" data-testid="salary-history-dialog">
          <DialogHeader>
            <DialogTitle>Salary History — {history?.row?.full_name}</DialogTitle>
            <DialogDescription>Effective-dated configuration. Nothing is synced to Payroll or Payslip.</DialogDescription>
          </DialogHeader>
          <Table>
            <TableHeader><TableRow>
              <TableHead>Effective Month</TableHead><TableHead>Eligible Gross</TableHead>
              <TableHead>20% Cap</TableHead><TableHead>Updated</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {(history?.records || []).length === 0 && (
                <TableRow><TableCell colSpan={4} className="text-center py-6 text-sm text-slate-500">No salary configured yet</TableCell></TableRow>
              )}
              {(history?.records || []).map((r) => (
                <TableRow key={r.effective_month}>
                  <TableCell>{r.effective_month}</TableCell>
                  <TableCell>{whole(r.gross_salary)}</TableCell>
                  <TableCell>{whole(r.cap)}</TableCell>
                  <TableCell className="text-xs text-slate-500">{r.updated_by || r.created_by || '—'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </DialogContent>
      </Dialog>

      <Dialog open={!!preview} onOpenChange={(o) => !o && setPreview(null)}>
        <DialogContent className="max-w-5xl max-h-[85vh] overflow-y-auto" data-testid="salary-import-preview-dialog">
          <DialogHeader>
            <DialogTitle>Excel Bulk Update — Preview</DialogTitle>
            <DialogDescription>
              Read-only preview. Nothing is saved until you confirm. Imported caps are ignored — HRMS recalculates them.
            </DialogDescription>
          </DialogHeader>
          {preview && (
            <>
              <div className="flex flex-wrap gap-2 text-xs">
                {Object.entries(preview.counts || {}).map(([k, v]) => (
                  <Badge key={k} variant="outline" data-testid={`import-count-${k}`}>{k}: {v}</Badge>
                ))}
                <Badge variant="outline">rows: {preview.total_rows}</Badge>
                <Badge variant="outline">total gross: {money(preview.total_new_gross)}</Badge>
              </div>
              <Table>
                <TableHeader><TableRow>
                  <TableHead>Row</TableHead><TableHead>Employee ID</TableHead><TableHead>Name</TableHead>
                  <TableHead>Old Gross</TableHead><TableHead>New Gross</TableHead>
                  <TableHead>Effective</TableHead><TableHead>Cap</TableHead>
                  <TableHead>State</TableHead><TableHead>Errors</TableHead>
                </TableRow></TableHeader>
                <TableBody>
                  {preview.rows.map((r) => (
                    <TableRow key={`${r.row}-${r.employee_code}`} data-testid={`import-row-${r.row}`}>
                      <TableCell className="text-xs">{r.row}</TableCell>
                      <TableCell className="text-xs">{r.employee_code}</TableCell>
                      <TableCell className="text-xs">{r.full_name || '—'}</TableCell>
                      <TableCell className="text-xs">{whole(r.old_gross)}</TableCell>
                      <TableCell className="text-xs">{whole(r.new_gross)}</TableCell>
                      <TableCell className="text-xs">{r.effective_month}</TableCell>
                      <TableCell className="text-xs">{whole(r.cap)}</TableCell>
                      <TableCell className="text-xs capitalize">{r.state}</TableCell>
                      <TableCell className="text-xs text-red-600">{(r.errors || []).join('; ') || '—'}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setPreview(null)}>Cancel</Button>
            <Button onClick={commit} disabled={busy} className="bg-[#063c88] hover:bg-[#04274f]" data-testid="salary-import-commit-btn">
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Confirm & Save'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default GrossSalaryTab;
