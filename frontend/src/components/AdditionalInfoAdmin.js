import { useState, useEffect, useCallback, useRef } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Loader2, Download, Eye, RotateCcw, ShieldCheck, Plus, Archive, Undo2, Pencil } from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Badge } from './ui/badge';
import { Textarea } from './ui/textarea';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from './ui/dialog';
import { useAuth } from '../contexts/AuthContext';
import { DynamicField } from './AdditionalInfoForm';
import { FieldConfigDialog } from './FieldConfigDialog';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const TONE = {
  not_submitted: 'bg-slate-100 text-slate-600 border-slate-200',
  draft: 'bg-blue-50 text-blue-700 border-blue-200',
  submitted: 'bg-amber-50 text-amber-700 border-amber-200',
  returned: 'bg-rose-50 text-rose-700 border-rose-200',
  verified: 'bg-emerald-50 text-emerald-700 border-emerald-200',
};
const TYPE_LABELS = {
  text: 'Single-line Text', textarea: 'Multiline Text', number: 'Number', email: 'Email',
  phone: 'Phone Number', date: 'Date', dropdown: 'Dropdown', checkbox: 'Checkbox',
};

/** HR/Admin: review, edit, return and verify Additional Employee Information,
 *  plus the dynamic field configuration. Reuses the existing table/modal design. */
export const AdditionalInfoAdmin = () => {
  const { getAuthHeaders } = useAuth();
  const [rows, setRows] = useState([]);
  const [fields, setFields] = useState([]);
  const [allFields, setAllFields] = useState([]);
  const [status, setStatus] = useState('all');
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(null);
  const openRef = useRef(null);
  const [detail, setDetail] = useState(null);
  const [values, setValues] = useState({});
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [configOpen, setConfigOpen] = useState(false);
  const [editField, setEditField] = useState(null);
  const [types, setTypes] = useState([]);
  const [showBuilder, setShowBuilder] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [a, b] = await Promise.all([
        axios.get(`${API}/admin/additional-info`, { headers: getAuthHeaders(), params: { status, search } }),
        axios.get(`${API}/admin/additional-info-fields`, { headers: getAuthHeaders() }),
      ]);
      setRows(a.data.rows || []);
      setFields(a.data.fields || []);
      setAllFields(b.data.fields || []);
      setTypes(b.data.types || []);
    } catch { setRows([]); } finally { setLoading(false); }
  }, [getAuthHeaders, status, search]);

  useEffect(() => { load(); }, [load]);

  const openRow = async (row, reveal = false) => {
    setOpen(row);
    openRef.current = row;
    setReason('');
    try {
      const r = await axios.get(`${API}/admin/additional-info/${row.employee_id}`,
        { headers: getAuthHeaders(), params: { reveal } });
      setDetail(r.data);
      setValues(r.data.values || {});
    } catch (e) {
      toast.error(e.response?.status === 403
        ? 'You are not authorised to view these details.'
        : 'Could not load this submission.');
      openRef.current = null;
      setOpen(null);
    }
  };

  const act = async (fn, msg) => {
    setBusy(true);
    try {
      await fn();
      toast.success(msg);
      await load();
      if (openRef.current) await openRow(openRef.current);
    }
    catch (e) { toast.error(e.response?.data?.detail || 'Action failed'); }
    finally { setBusy(false); }
  };

  const exportXlsx = async (sensitive) => {
    try {
      const r = await axios.get(`${API}/admin/additional-info-export`, {
        headers: getAuthHeaders(), responseType: 'blob',
        params: { status, search, include_sensitive: sensitive },
      });
      const url = URL.createObjectURL(new Blob([r.data]));
      const a = document.createElement('a');
      a.href = url;
      a.download = sensitive
        ? 'additional-information-full.xlsx'
        : 'additional-information-masked.xlsx';
      a.click();
      URL.revokeObjectURL(url);
      toast.success(sensitive ? 'Full export downloaded (audited)' : 'Export downloaded (Aadhaar/PAN masked)');
    } catch (e) {
      toast.error(e.response?.status === 403
        ? 'You are not authorised to export this information.'
        : 'The export could not be generated. Please try again.');
    }
  };

  return (
    <div className="space-y-5 mt-8" data-testid="additional-info-admin">
      <div className="card-premium overflow-hidden">
        <div className="p-4 sm:p-5 border-b border-slate-100 flex flex-wrap items-end gap-3">
          <div>
            <h3 className="text-base font-semibold text-slate-900" style={{ fontFamily: 'Outfit' }}>
              Additional Employee Information
            </h3>
            <p className="text-xs text-slate-500">Review, correct, return or verify employee submissions.</p>
          </div>
          <div className="flex flex-wrap items-end gap-2 ml-auto">
            <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search employee"
              className="rounded-lg h-9 w-48" data-testid="ai-admin-search" />
            <Select value={status} onValueChange={setStatus}>
              <SelectTrigger className="rounded-lg h-9 w-48" data-testid="ai-admin-status"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All statuses</SelectItem>
                <SelectItem value="draft">Draft</SelectItem>
                <SelectItem value="submitted">Submitted / Pending Verification</SelectItem>
                <SelectItem value="returned">Returned for Correction</SelectItem>
                <SelectItem value="verified">Verified</SelectItem>
              </SelectContent>
            </Select>
            <Button variant="outline" className="rounded-lg h-9" onClick={() => exportXlsx(false)} data-testid="ai-export">
              <Download className="w-4 h-4 mr-2" /> Excel
            </Button>
            <Button variant="outline" className="rounded-lg h-9" onClick={() => exportXlsx(true)} data-testid="ai-export-full">
              <Download className="w-4 h-4 mr-2" /> Excel with full Aadhaar/PAN
            </Button>
            <Button variant="outline" className="rounded-lg h-9" onClick={() => setShowBuilder((v) => !v)} data-testid="ai-toggle-builder">
              Field configuration
            </Button>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-[13px]" data-testid="ai-admin-table">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-3 py-2 text-left">Employee</th>
                <th className="px-3 py-2 text-left">Department</th>
                <th className="px-3 py-2 text-left">Status</th>
                <th className="px-3 py-2 text-left">Aadhaar</th>
                <th className="px-3 py-2 text-left">PAN</th>
                <th className="px-3 py-2 text-center">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading && <tr><td colSpan="6" className="px-3 py-8 text-center text-slate-400"><Loader2 className="w-4 h-4 animate-spin inline" /></td></tr>}
              {!loading && rows.length === 0 && <tr><td colSpan="6" className="px-3 py-8 text-center text-slate-400" data-testid="ai-admin-empty">No submissions yet</td></tr>}
              {!loading && rows.map((r) => (
                <tr key={r.employee_id} className="hover:bg-slate-50" data-testid={`ai-row-${r.employee_id}`}>
                  <td className="px-3 py-2"><span className="font-medium text-slate-800">{r.emp_name}</span>
                    <span className="block text-[11px] text-slate-400">{r.emp_code}</span></td>
                  <td className="px-3 py-2 text-slate-600">{r.department || '—'}</td>
                  <td className="px-3 py-2"><Badge className={`${TONE[r.status]} text-[11px]`}>{r.status_label}</Badge></td>
                  <td className="px-3 py-2 text-slate-500 font-mono text-[11px]">{r.values?.aadhaar_number || '—'}</td>
                  <td className="px-3 py-2 text-slate-500 font-mono text-[11px]">{r.values?.pan_number || '—'}</td>
                  <td className="px-3 py-2 text-center">
                    <Button size="sm" variant="outline" className="rounded-lg h-8" onClick={() => openRow(r)} data-testid={`ai-review-${r.employee_id}`}>Review</Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {showBuilder && (
        <div className="card-premium p-4 sm:p-5" data-testid="ai-form-builder">
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            <div>
              <h4 className="text-sm font-semibold text-slate-800">
                Additional Information field configuration
              </h4>
              <p className="text-[11px] text-slate-500">
                Label, type, mandatory status, display order and the options employees can choose from.
              </p>
            </div>
            <Button className="rounded-lg h-9 bg-[#063c88] hover:bg-[#052e68]"
              onClick={() => { setEditField(null); setConfigOpen(true); }}
              data-testid="ai-add-field"><Plus className="w-4 h-4 mr-1" /> Add Field</Button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-[12px]" data-testid="ai-fields-table">
              <thead className="bg-slate-50 text-slate-600"><tr>
                <th className="px-3 py-2 text-left">Label</th><th className="px-3 py-2 text-left">Type</th>
                <th className="px-3 py-2 text-left">Options</th>
                <th className="px-3 py-2 text-center">Mandatory</th><th className="px-3 py-2 text-center">Order</th>
                <th className="px-3 py-2 text-left">State</th><th className="px-3 py-2 text-center">Action</th>
              </tr></thead>
              <tbody className="divide-y divide-slate-100">
                {allFields.map((f) => (
                  <tr key={f.id} className="hover:bg-slate-50" data-testid={`ai-field-row-${f.id}`}>
                    <td className="px-3 py-2 font-medium text-slate-800" data-testid={`ai-field-label-${f.id}`}>
                      {f.label}
                    </td>
                    <td className="px-3 py-2 text-slate-600">
                      {TYPE_LABELS[f.type] || f.type}
                      {f.access === 'sensitive' && (
                        <Badge className="ml-2 bg-rose-50 text-rose-700 border-rose-200 text-[10px]">protected</Badge>
                      )}
                    </td>
                    <td className="px-3 py-2 text-slate-500" data-testid={`ai-field-options-${f.id}`}>
                      {(f.active_options || []).length
                        ? (f.active_options || []).map((o) => o.label).join(', ')
                        : '—'}
                    </td>
                    <td className="px-3 py-2 text-center" data-testid={`ai-field-required-${f.id}`}>
                      {f.required ? 'Yes' : 'No'}
                    </td>
                    <td className="px-3 py-2 text-center text-slate-500">{f.order}</td>
                    <td className="px-3 py-2">{f.archived
                      ? <Badge className="bg-slate-100 text-slate-500 border-slate-200 text-[10px]">Archived</Badge>
                      : f.active === false
                        ? <Badge className="bg-amber-50 text-amber-700 border-amber-200 text-[10px]">Hidden</Badge>
                        : <Badge className="bg-emerald-50 text-emerald-700 border-emerald-200 text-[10px]">Active</Badge>}</td>
                    <td className="px-3 py-2 text-center whitespace-nowrap">
                      <Button size="sm" variant="outline" className="rounded-lg h-7 mr-1"
                        onClick={() => { setEditField(f); setConfigOpen(true); }}
                        data-testid={`ai-edit-field-${f.id}`}>
                        <Pencil className="w-3 h-3 mr-1" /> Edit</Button>
                      {f.access !== 'sensitive' && (f.archived
                        ? <Button size="sm" variant="outline" className="rounded-lg h-7" data-testid={`ai-restore-${f.id}`}
                          onClick={() => act(() => axios.post(`${API}/admin/additional-info-fields/${f.id}/restore`, {}, { headers: getAuthHeaders() }), 'Field restored')}>
                          <Undo2 className="w-3 h-3 mr-1" /> Restore</Button>
                        : <Button size="sm" variant="outline" className="rounded-lg h-7" data-testid={`ai-archive-${f.id}`}
                          onClick={() => act(() => axios.delete(`${API}/admin/additional-info-fields/${f.id}`, { headers: getAuthHeaders() }), 'Field archived — employee values kept')}>
                          <Archive className="w-3 h-3 mr-1" /> Archive</Button>)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="text-[11px] text-slate-500 mt-3">
            Archiving hides a field from new forms; every stored employee value, submission and audit entry is retained.
            Renaming, retyping or re-ordering a field keeps its identity, so existing values stay attached.
          </p>
        </div>
      )}

      <FieldConfigDialog
        open={configOpen}
        field={editField}
        types={types}
        nextOrder={allFields.length + 1}
        busy={busy}
        onClose={() => { setConfigOpen(false); setEditField(null); }}
        onSave={async (payload, setError) => {
          setBusy(true);
          try {
            if (editField) {
              await axios.put(`${API}/admin/additional-info-fields/${editField.id}`, payload,
                { headers: getAuthHeaders() });
              toast.success('Field configuration saved');
            } else {
              await axios.post(`${API}/admin/additional-info-fields`, payload,
                { headers: getAuthHeaders() });
              toast.success('Field added');
            }
            setConfigOpen(false);
            setEditField(null);
            await load();
          } catch (e) {
            // A failed save leaves the stored configuration exactly as it was.
            setError(e.response?.data?.detail
              || 'The configuration could not be saved. Nothing was changed.');
          } finally { setBusy(false); }
        }}
      />

      <Dialog open={!!open} onOpenChange={(o) => { if (!o) { openRef.current = null; setOpen(null); setDetail(null); } }}>
        <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-3xl max-h-[88vh] overflow-y-auto" data-testid="ai-review-dialog">
          <DialogHeader>
            <DialogTitle style={{ fontFamily: 'Outfit' }}>{open?.emp_name}</DialogTitle>
            <DialogDescription data-testid="ai-review-status">
              {open?.emp_code} · {open?.department || '—'} · {detail?.status_label || open?.status_label}
            </DialogDescription>
          </DialogHeader>
          {!detail ? <Loader2 className="w-5 h-5 animate-spin text-slate-400 mx-auto my-8" /> : (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <Button size="sm" variant="outline" className="rounded-lg" onClick={() => openRow(open, true)} data-testid="ai-reveal">
                  <Eye className="w-3.5 h-3.5 mr-1" /> Reveal full Aadhaar / PAN
                </Button>
                {detail.sensitive_masked === false && <Badge className="bg-rose-50 text-rose-700 border-rose-200 text-[11px]">Full values shown — this reveal is audited</Badge>}
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {(detail.fields || []).map((f) => (
                  <div key={f.id} className={f.type === 'textarea' ? 'sm:col-span-2' : ''}>
                    <Label className="text-xs font-medium text-slate-700">{f.label}{f.required && <span className="text-red-500"> *</span>}</Label>
                    <DynamicField field={f} value={values[f.id]} onChange={(v) => setValues((s) => ({ ...s, [f.id]: v }))} />
                  </div>
                ))}
              </div>
              {(detail.archived_fields || []).length > 0 && (
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-3" data-testid="ai-archived-values">
                  <p className="text-[11px] font-medium text-slate-600 mb-1">Archived fields (historical values retained)</p>
                  {detail.archived_fields.map((f) => (
                    <p key={f.id} className="text-[11px] text-slate-500">
                      {f.label}: {(detail.display_values || {})[f.id] || String(detail.values[f.id] ?? '—')}
                    </p>
                  ))}
                </div>
              )}
              <div>
                <Label className="text-xs font-medium text-slate-700">Correction remark (required to return)</Label>
                <Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={2}
                  className="mt-1.5 rounded-lg" data-testid="ai-return-reason" />
              </div>
              <div className="flex flex-wrap gap-2">
                <Button variant="outline" className="rounded-lg" disabled={busy}
                  onClick={() => act(() => axios.put(`${API}/admin/additional-info/${open.employee_id}`, { values }, { headers: getAuthHeaders() }), 'Saved')}
                  data-testid="ai-hr-save">Save corrections</Button>
                {detail.status !== 'verified' && <Button variant="outline" className="rounded-lg text-rose-700 border-rose-200" disabled={busy}
                  onClick={() => act(() => axios.post(`${API}/admin/additional-info/${open.employee_id}/return`, { reason }, { headers: getAuthHeaders() }), 'Returned for correction')}
                  data-testid="ai-hr-return"><RotateCcw className="w-4 h-4 mr-1" /> Return for correction</Button>}
                {detail.status !== 'verified' && <Button className="rounded-lg bg-[#063c88] hover:bg-[#052e68]" disabled={busy}
                  onClick={() => act(() => axios.post(`${API}/admin/additional-info/${open.employee_id}/verify`, {}, { headers: getAuthHeaders() }), 'Verified and synchronised to the profile')}
                  data-testid="ai-hr-verify"><ShieldCheck className="w-4 h-4 mr-1" /> Verify</Button>}
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
};
