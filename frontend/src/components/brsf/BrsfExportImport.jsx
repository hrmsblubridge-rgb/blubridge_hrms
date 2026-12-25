import React, { useRef, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Button } from '../ui/button';
import { Badge } from '../ui/badge';
import { Input } from '../ui/input';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '../ui/dialog';
import { FileSpreadsheet, Download, Upload, Loader2 } from 'lucide-react';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const monthLabel = (m) => new Date(`${m}-01T00:00:00`).toLocaleString('en-US', { month: 'long', year: 'numeric' });
const policyVersion = (m) => ((m || '').slice(0, 7) >= '2026-10' ? 'V2' : 'V1');

export const BrsfExportImport = ({ month, headers, onImported, importDisabled }) => {
  const fileRef = useRef(null);
  const [busy, setBusy] = useState('');
  const [preview, setPreview] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [moneyQuery, setMoneyQuery] = useState('');

  const download = async (format) => {
    setBusy(format);
    try {
      const res = await axios.get(`${API}/brsf/export`, {
        params: { month, format }, headers, responseType: 'blob',
      });
      const disposition = res.headers?.['content-disposition'] || '';
      const named = /filename="?([^";]+)"?/.exec(disposition)?.[1];
      const url = URL.createObjectURL(res.data);
      const a = document.createElement('a');
      a.href = url;
      a.download = named || `BRSF_Star_Reward_${monthLabel(month).replace(' ', '_')}_${policyVersion(month)}.${format}`;
      a.click();
      URL.revokeObjectURL(url);
      toast.success(`${format.toUpperCase()} exported for ${monthLabel(month)}`);
    } catch (e) {
      let detail = e.response?.data?.detail;
      if (!detail && e.response?.data instanceof Blob) {
        try { detail = JSON.parse(await e.response.data.text())?.detail; } catch { /* keep default */ }
      }
      toast.error(detail || 'Export failed');
    } finally {
      setBusy('');
    }
  };

  const upload = async (file) => {
    if (!file) return;
    setBusy('import');
    try {
      const form = new FormData();
      form.append('month', month);
      form.append('file', file);
      const res = await axios.post(`${API}/brsf/import/preview`, form, { headers });
      setPreview(res.data);
      if (!res.data.changes.length && !res.data.errors.length) {
        toast.info('No changed star values found in this file');
      }
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Could not read this file');
    } finally {
      setBusy('');
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const confirmImport = async () => {
    setConfirming(true);
    try {
      const res = await axios.post(`${API}/brsf/import/confirm`, { batch_id: preview.batch_id }, { headers });
      toast.success(res.data.message);
      if (res.data.failed?.length) toast.error(`${res.data.failed.length} value(s) could not be applied`);
      setPreview(null);
      onImported();
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Import failed');
    } finally {
      setConfirming(false);
    }
  };

  const s = preview?.summary;

  return (
    <>
      <Button variant="outline" onClick={() => download('xlsx')} disabled={!!busy} className="rounded-lg" data-testid="brsf-export-xlsx">
        {busy === 'xlsx' ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <FileSpreadsheet className="w-4 h-4 mr-2" />}
        Export Excel
      </Button>
      {policyVersion(month) === 'V1' && (
        <Button variant="outline" onClick={() => download('csv')} disabled={!!busy} className="rounded-lg" data-testid="brsf-export-csv">
          {busy === 'csv' ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Download className="w-4 h-4 mr-2" />}
          Export CSV
        </Button>
      )}
      <Button variant="outline" onClick={() => fileRef.current?.click()} disabled={!!busy || importDisabled}
        title={importDisabled ? 'Import is available only for completed months' : 'Import an edited BRSF sheet'}
        className="rounded-lg" data-testid="brsf-import-btn">
        {busy === 'import' ? <Loader2 className="w-4 h-4 mr-2 animate-spin" /> : <Upload className="w-4 h-4 mr-2" />}
        {policyVersion(month) === 'V1' ? 'Import Excel/CSV' : 'Import Excel'}
      </Button>
      <input ref={fileRef} type="file" accept=".xlsx,.xlsm,.csv" className="hidden"
        onChange={(e) => upload(e.target.files?.[0])} data-testid="brsf-import-input" />

      <Dialog open={!!preview} onOpenChange={(v) => !v && setPreview(null)}>
        <DialogContent className="max-w-5xl" data-testid="brsf-import-preview-dialog">
          <DialogHeader>
            <DialogTitle data-testid="brsf-import-preview-title">
              Import Preview — {monthLabel(month)} · Star Reward Policy {preview?.policy_version || policyVersion(month)}
            </DialogTitle>
            <DialogDescription>
              Nothing is saved until you confirm. Blank cells are left untouched; total columns are always recalculated by the HRMS.
              {preview?.effective_weeks ? ` This month is calculated over ${preview.effective_weeks} effective week(s).` : ''}
              {preview?.filename ? ` File: ${preview.filename}.` : ''}
            </DialogDescription>
          </DialogHeader>

          {s && (
            <div className="grid grid-cols-3 sm:grid-cols-6 gap-2" data-testid="brsf-import-summary">
              {[['Employees in File', s.employees_in_file],
                [s.modified_employees === undefined ? 'Valid Employees' : 'Modified Employees',
                  s.modified_employees === undefined ? s.valid_employees : s.modified_employees],
                ['Changed Values', s.changed_values], ['No Change', s.no_change],
                ['Errors', s.errors],
                [s.conflicts === undefined ? 'Skipped' : 'Conflicts',
                  s.conflicts === undefined ? s.skipped : s.conflicts]].map(([label, value]) => (
                <div key={label} className="p-3 rounded-lg bg-slate-50 border border-slate-200 text-center">
                  <p className="text-lg font-bold text-slate-900 number-display">{value}</p>
                  <p className="text-[11px] text-slate-500">{label}</p>
                </div>
              ))}
            </div>
          )}

          {!!preview?.monetary?.length && (
            <div className="mt-3 border border-slate-200 rounded-lg" data-testid="brsf-import-monetary">
              <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 bg-slate-50 border-b border-slate-200">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">Monetary impact (preview only — nothing is paid or approved)</p>
                <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
                  <span>Current <span className="number-display font-semibold text-slate-900">₹{Number(preview.monetary_totals?.current_reward_total || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</span></span>
                  <span>Proposed <span className="number-display font-semibold text-slate-900">₹{Number(preview.monetary_totals?.proposed_reward_total || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</span></span>
                  <span data-testid="brsf-import-net-difference">Net <span className={`number-display font-semibold ${(preview.monetary_totals?.net_difference || 0) < 0 ? 'text-rose-700' : 'text-emerald-700'}`}>₹{Number(preview.monetary_totals?.net_difference || 0).toLocaleString('en-IN', { minimumFractionDigits: 2 })}</span></span>
                  <span>{preview.monetary_totals?.increases || 0} up · {preview.monetary_totals?.decreases || 0} down{preview.monetary_totals?.excluded_employees ? ` · ${preview.monetary_totals.excluded_employees} excluded` : ''}</span>
                </div>
              </div>
              <div className="px-3 py-2 border-b border-slate-100">
                <Input value={moneyQuery} onChange={(e) => setMoneyQuery(e.target.value)} placeholder="Search employee or team" className="h-8 text-xs max-w-xs" data-testid="brsf-import-monetary-search" />
              </div>
              <div className="max-h-[28vh] overflow-auto">
                <table className="w-full text-sm" data-testid="brsf-import-monetary-table">
                  <thead className="bg-white text-xs uppercase text-slate-500 sticky top-0">
                    <tr className="text-left">
                      <th className="px-3 py-2">Employee</th>
                      <th className="px-3 py-2">Team</th>
                      <th className="px-3 py-2">Criteria</th>
                      <th className="px-3 py-2 text-right">Stars</th>
                      <th className="px-3 py-2 text-right">Rating</th>
                      <th className="px-3 py-2 text-right">Extra Days</th>
                      <th className="px-3 py-2 text-right">Cap</th>
                      <th className="px-3 py-2 text-right">Rate</th>
                      <th className="px-3 py-2 text-right">Current Reward</th>
                      <th className="px-3 py-2 text-right">Proposed Reward</th>
                      <th className="px-3 py-2 text-right">Difference</th>
                      <th className="px-3 py-2 text-right">Recognition</th>
                      <th className="px-3 py-2">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {preview.monetary
                      .filter((m) => !moneyQuery || `${m.employee} ${m.employee_code} ${m.team}`.toLowerCase().includes(moneyQuery.toLowerCase()))
                      .map((m, i) => (
                      <tr key={m.employee_id} data-testid={`brsf-import-monetary-row-${i}`} className="hover:bg-slate-50">
                        <td className="px-3 py-2">
                          <p className="font-medium text-slate-900">{m.employee}</p>
                          <p className="text-[11px] text-slate-500 number-display">{m.employee_code}</p>
                        </td>
                        <td className="px-3 py-2 text-slate-600">{m.team || '—'}</td>
                        <td className="px-3 py-2 text-xs text-slate-600 number-display">{m.criteria}</td>
                        <td className="px-3 py-2 text-right number-display">{m.current_stars} → <span className="font-semibold">{m.proposed_stars}</span></td>
                        <td className="px-3 py-2 text-right number-display">{m.current_rating} → {m.proposed_rating}</td>
                        <td className="px-3 py-2 text-right number-display">{m.verified_extra_days}</td>
                        <td className="px-3 py-2 text-right number-display">{m.cap == null ? '—' : `₹${Number(m.cap).toLocaleString('en-IN')}`}</td>
                        <td className="px-3 py-2 text-right number-display">{m.payout_rate}</td>
                        <td className="px-3 py-2 text-right number-display">{m.current_reward == null ? '—' : `₹${Number(m.current_reward).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`}</td>
                        <td className="px-3 py-2 text-right number-display font-semibold">{m.proposed_reward == null ? '—' : `₹${Number(m.proposed_reward).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`}</td>
                        <td className={`px-3 py-2 text-right number-display ${m.difference < 0 ? 'text-rose-700' : m.difference > 0 ? 'text-emerald-700' : 'text-slate-500'}`}>
                          {m.difference == null ? '—' : `₹${Number(m.difference).toLocaleString('en-IN', { minimumFractionDigits: 2 })}`}
                        </td>
                        <td className="px-3 py-2 text-right number-display">{m.current_recognition} → {m.proposed_recognition}</td>
                        <td className="px-3 py-2">
                          <Badge variant="outline" className={`text-xs ${m.status === 'Configured' ? 'bg-slate-50 text-slate-600 border-slate-200' : 'bg-amber-50 text-amber-700 border-amber-200'}`}>
                            {m.status === 'Configured' ? 'Configured' : m.status}
                          </Badge>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          <div className="max-h-[45vh] overflow-auto mt-2">
            <table className="w-full text-sm" data-testid="brsf-import-preview-table">
              <thead className="bg-slate-50 text-xs uppercase text-slate-500 sticky top-0">
                <tr className="text-left">
                  <th className="px-3 py-2">Row</th>
                  <th className="px-3 py-2">Employee</th>
                  <th className="px-3 py-2">Criterion</th>
                  <th className="px-3 py-2 text-right">Existing Final</th>
                  <th className="px-3 py-2 text-right">Imported</th>
                  <th className="px-3 py-2">Weekly Allocation</th>
                  <th className="px-3 py-2">Status</th>
                </tr>
              </thead>
              <tbody>
                {(preview?.changes || []).map((c, i) => (
                  <tr key={`c${i}`} className="border-b border-slate-100" data-testid={`brsf-import-change-${i}`}>
                    <td className="px-3 py-2 text-slate-500">{c.row}</td>
                    <td className="px-3 py-2">{c.employee}</td>
                    <td className="px-3 py-2">{c.code} · {c.criteria}</td>
                    <td className="px-3 py-2 text-right number-display">{c.existing}</td>
                    <td className="px-3 py-2 text-right number-display font-semibold">{c.imported}</td>
                    <td className="px-3 py-2 text-xs text-slate-600 number-display" data-testid={`brsf-import-distribution-${i}`}>
                      {c.distribution ? c.distribution.join(' · ') : '—'}
                    </td>
                    <td className="px-3 py-2">
                      <Badge variant="outline" className="text-xs bg-emerald-50 text-emerald-700 border-emerald-200">
                        {c.status && c.status !== 'Modified' ? c.status : 'Valid'}
                      </Badge>
                    </td>
                  </tr>
                ))}
                {(preview?.errors || []).map((c, i) => (
                  <tr key={`e${i}`} className="border-b border-slate-100 bg-rose-50/40" data-testid={`brsf-import-error-${i}`}>
                    <td className="px-3 py-2 text-slate-500">{c.row}</td>
                    <td className="px-3 py-2">{c.employee}</td>
                    <td className="px-3 py-2">{c.code} · {c.criteria}</td>
                    <td className="px-3 py-2 text-right number-display">{c.existing}</td>
                    <td className="px-3 py-2 text-right number-display font-semibold">{String(c.imported)}</td>
                    <td className="px-3 py-2 text-xs text-slate-600 number-display">
                      {c.distribution ? c.distribution.join(' · ') : '—'}
                    </td>
                    <td className="px-3 py-2 text-rose-700 text-xs">{c.status === 'Conflict' ? 'Conflict' : 'Invalid'} — {c.message}</td>
                  </tr>
                ))}
                {(preview?.skipped || []).map((c, i) => (
                  <tr key={`s${i}`} className="border-b border-slate-100" data-testid={`brsf-import-skipped-${i}`}>
                    <td className="px-3 py-2 text-slate-500">{c.row}</td>
                    <td className="px-3 py-2">{c.employee}</td>
                    <td className="px-3 py-2 text-slate-400" colSpan={4}>—</td>
                    <td className="px-3 py-2 text-slate-500 text-xs">Skipped — {c.reason}</td>
                  </tr>
                ))}
                {preview && !preview.changes.length && !preview.errors.length && !preview.skipped.length && (
                  <tr><td colSpan={7} className="px-3 py-8 text-center text-slate-500">
                    Every value in this file already matches the HRMS — nothing to import.
                  </td></tr>
                )}
              </tbody>
            </table>
          </div>

          <DialogFooter>
            <Button variant="outline" onClick={() => setPreview(null)} data-testid="brsf-import-cancel">Cancel</Button>
            <Button onClick={confirmImport} disabled={confirming || !preview?.changes?.length || !!preview?.blocked}
              title={preview?.blocked ? 'Correct the invalid or conflicting values and upload the workbook again' : undefined}
              className="bg-[#063c88] text-white" data-testid="brsf-import-confirm">
              {confirming && <Loader2 className="w-4 h-4 mr-2 animate-spin" />}
              Confirm Import{preview?.changes?.length ? ` (${preview.changes.length})` : ''}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
};

export default BrsfExportImport;
