import { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { PackagePlus, Eye, Pencil, XCircle, CalendarPlus, AlertTriangle, Clock } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Textarea } from '../components/ui/textarea';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '../components/ui/dialog';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../components/ui/table';
import { DatePicker } from '../components/ui/date-picker';
import { API, todayIST, fmtD, errMsg, StatusBadges, requestedLabel, SearchableSelect, RequestDetails } from '../components/asset-request/shared';

const RequestForm = ({ headers, initial, onClose, onSaved }) => {
  const [opts, setOpts] = useState({ asset_types: [], assets: [], available_by_type: {} });
  const [mode, setMode] = useState(initial?.requested?.mode || 'type');
  const [assetType, setAssetType] = useState(initial?.requested?.asset_type || '');
  const [assetId, setAssetId] = useState(initial?.requested?.asset_id || '');
  const [from, setFrom] = useState(initial?.from_date || '');
  const [to, setTo] = useState(initial?.to_date || '');
  const [reason, setReason] = useState(initial?.reason || '');
  const [saving, setSaving] = useState(false);
  useEffect(() => { axios.get(`${API}/employee/asset-requests/options`, { headers }).then((r) => setOpts(r.data)).catch(() => toast.error('Could not load asset options')); }, [headers]);
  const avail = assetType ? (opts.available_by_type[assetType] || 0) : null;
  const submit = async () => {
    if (mode === 'type' && !assetType) return toast.error('Select the Asset Type');
    if (mode === 'existing' && !assetId) return toast.error('Select an asset');
    if (!from || !to) return toast.error('From Date and To Date are required');
    if (to < from) return toast.error('To Date must be on or after From Date');
    if (!reason.trim()) return toast.error('Reason is required');
    setSaving(true);
    const body = { mode, asset_type: assetType, asset_id: mode === 'existing' ? assetId : null, from_date: from, to_date: to, reason };
    try {
      if (initial) await axios.put(`${API}/employee/asset-requests/${initial.id}`, body, { headers });
      else await axios.post(`${API}/employee/asset-requests`, body, { headers });
      toast.success(initial ? 'Request updated' : 'Request submitted — status: Pending');
      onSaved();
    } catch (e) { toast.error(errMsg(e, 'Could not save the request')); } finally { setSaving(false); }
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg" data-testid="asset-request-form">
        <DialogHeader><DialogTitle>{initial ? `Edit ${initial.request_id}` : 'New Asset Request'}</DialogTitle></DialogHeader>
        <div className="space-y-3">
          <div className="flex gap-4 text-sm">
            <label className="flex items-center gap-1.5 cursor-pointer"><input type="radio" checked={mode === 'type'} onChange={() => setMode('type')} data-testid="mode-type" />Request by asset type</label>
            <label className="flex items-center gap-1.5 cursor-pointer"><input type="radio" checked={mode === 'existing'} onChange={() => setMode('existing')} data-testid="mode-existing" />Select an existing asset</label>
          </div>
          {mode === 'type' ? (
            <div>
              <label className="text-xs font-medium text-slate-500">Asset Type *</label>
              <SearchableSelect testId="asset-type-select" value={assetType} onChange={setAssetType} placeholder="e.g. Laptop"
                options={opts.asset_types.map((t) => ({ value: t, label: t }))} />
              {assetType && (
                <div className="text-xs mt-1" data-testid="asset-availability">
                  Availability: {avail > 0 ? <span className="text-emerald-700">{avail} available</span> : <span className="text-amber-700">Not available right now — you can still request it; IT will arrange one.</span>}
                </div>
              )}
            </div>
          ) : (
            <div>
              <label className="text-xs font-medium text-slate-500">Asset *</label>
              <SearchableSelect testId="asset-select" value={assetId} onChange={setAssetId} placeholder="Search by name or ID"
                options={opts.assets.map((a) => ({ value: a.asset_id, label: `${[a.brand, a.model || a.name].filter(Boolean).join(' ') || a.category} · ${a.asset_id}`, hint: `${a.category} · ${a.availability}` }))} />
              {opts.assets.length === 0 && <div className="text-xs text-amber-700 mt-1">No assets are listed — switch to “Request by asset type”.</div>}
            </div>
          )}
          <div className="grid grid-cols-2 gap-3">
            <div><label className="text-xs font-medium text-slate-500">From Date *</label><DatePicker value={from} onChange={setFrom} min={todayIST()} data-testid="from-date" /></div>
            <div><label className="text-xs font-medium text-slate-500">To Date *</label><DatePicker value={to} onChange={setTo} min={from || todayIST()} data-testid="to-date" /></div>
          </div>
          <div><label className="text-xs font-medium text-slate-500">Reason *</label><Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} data-testid="reason-input" /></div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Close</Button>
          <Button onClick={submit} disabled={saving} data-testid="submit-request-btn">{saving ? 'Saving…' : initial ? 'Save Changes' : 'Submit Request'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

const ExtensionForm = ({ r, headers, onClose, onSaved }) => {
  const [date, setDate] = useState('');
  const [reason, setReason] = useState('');
  const submit = async () => {
    if (!date || date <= r.approved_to_date) return toast.error(`Pick a date after ${fmtD(r.approved_to_date)}`);
    if (!reason.trim()) return toast.error('Reason is required');
    try {
      await axios.post(`${API}/employee/asset-requests/${r.id}/extension`, { requested_to_date: date, reason }, { headers });
      toast.success('Extension requested — awaiting approval');
      onSaved();
    } catch (e) { toast.error(errMsg(e, 'Could not request the extension')); }
  };
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md" data-testid="extension-form">
        <DialogHeader><DialogTitle>Request Extension — {r.request_id}</DialogTitle></DialogHeader>
        <div className="space-y-3">
          <div className="text-sm text-slate-600">Current approved return date: <b>{fmtD(r.approved_to_date)}</b></div>
          <div><label className="text-xs font-medium text-slate-500">Requested New Return Date *</label><DatePicker value={date} onChange={setDate} min={r.approved_to_date} data-testid="extension-date" /></div>
          <div><label className="text-xs font-medium text-slate-500">Reason *</label><Textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} data-testid="extension-reason" /></div>
        </div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Close</Button><Button onClick={submit} data-testid="extension-submit-btn">Submit</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

const ReminderBanner = ({ rows }) => {
  const today = todayIST();
  const tomorrow = new Date(new Date(`${today}T00:00:00Z`).getTime() + 86400000).toISOString().slice(0, 10);
  const live = rows.filter((r) => r.status === 'Handed Over');
  const overdue = live.filter((r) => r.overdue);
  const dueSoon = live.filter((r) => !r.overdue && [today, tomorrow].includes(r.approved_to_date));
  if (!overdue.length && !dueSoon.length) return null;
  return (
    <div className="space-y-2" data-testid="asset-reminder-banner">
      {overdue.map((r) => (
        <div key={r.id} className="flex items-start gap-2 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800" data-testid={`overdue-banner-${r.request_id}`}>
          <AlertTriangle className="w-4 h-4 mt-0.5 shrink-0" />
          <span><b>{r.request_id}</b> — {requestedLabel(r)} was due back on <b>{fmtD(r.approved_to_date)}</b> and is overdue. Please return it{r.extension_pending ? ' (your extension request is still pending)' : ' or request an extension'}.</span>
        </div>
      ))}
      {dueSoon.map((r) => (
        <div key={r.id} className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800" data-testid={`due-banner-${r.request_id}`}>
          <Clock className="w-4 h-4 mt-0.5 shrink-0" />
          <span><b>{r.request_id}</b> — {requestedLabel(r)} is due back {r.approved_to_date === today ? 'today' : 'tomorrow'} (<b>{fmtD(r.approved_to_date)}</b>).</span>
        </div>
      ))}
    </div>
  );
};

export default function EmployeeAssetRequest() {
  const { token } = useAuth();
  const headers = useMemo(() => ({ Authorization: `Bearer ${token}` }), [token]);
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const [form, setForm] = useState(null);
  const [ext, setExt] = useState(null);
  const [view, setView] = useState(null);
  const load = useCallback(() => {
    setLoading(true);
    axios.get(`${API}/employee/asset-requests`, { headers }).then((r) => setRows(r.data)).catch(() => toast.error('Could not load requests')).finally(() => setLoading(false));
  }, [headers]);
  useEffect(() => { load(); }, [load]);
  const openView = async (r) => {
    try { const res = await axios.get(`${API}/employee/asset-requests/${r.id}`, { headers }); setView(res.data); } catch { toast.error('Could not load the request'); }
  };
  const cancel = async (r) => {
    if (!window.confirm(`Cancel ${r.request_id}?`)) return;
    try { await axios.post(`${API}/employee/asset-requests/${r.id}/cancel`, {}, { headers }); toast.success('Request cancelled'); load(); } catch (e) { toast.error(errMsg(e, 'Could not cancel')); }
  };
  const actions = (r, p = '') => (
    <>
      <Button size="sm" variant="ghost" onClick={() => openView(r)} data-testid={`${p}view-${r.request_id}`}><Eye className="w-4 h-4" /></Button>
      {r.status === 'Pending' && <>
        <Button size="sm" variant="ghost" onClick={() => setForm(r)} data-testid={`${p}edit-${r.request_id}`}><Pencil className="w-4 h-4" /></Button>
        <Button size="sm" variant="ghost" className="text-red-600" onClick={() => cancel(r)} data-testid={`${p}cancel-${r.request_id}`}><XCircle className="w-4 h-4" /></Button>
      </>}
      {['Approved', 'Handed Over'].includes(r.status) && !r.extension_pending && (
        <Button size="sm" variant="outline" onClick={() => setExt(r)} data-testid={`${p}extend-${r.request_id}`}><CalendarPlus className="w-4 h-4 mr-1" />Extend</Button>
      )}
    </>
  );
  const shown = rows.filter((r) => !search || `${r.request_id} ${requestedLabel(r)} ${r.status}`.toLowerCase().includes(search.toLowerCase()));
  return (
    <div className="space-y-6" data-testid="employee-asset-request-page">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2"><PackagePlus className="w-6 h-6" />Asset Request</h1>
          <p className="text-sm text-slate-500">Request a company asset for a period — even if none is available right now.</p>
        </div>
        <Button onClick={() => setForm({})} data-testid="new-asset-request-btn"><PackagePlus className="w-4 h-4 mr-1" />New Request</Button>
      </div>
      <ReminderBanner rows={rows} />
      <Card><CardContent className="p-0">
        <div className="p-3 border-b"><Input placeholder="Search my requests…" value={search} onChange={(e) => setSearch(e.target.value)} className="max-w-xs" data-testid="my-requests-search" /></div>
        <div className="md:hidden divide-y" data-testid="my-requests-cards">
          {!loading && shown.length === 0 && <div className="text-center text-slate-400 py-8 text-sm">No asset requests yet.</div>}
          {shown.map((r) => (
            <div key={r.id} className="p-3 space-y-2" data-testid={`my-request-card-${r.request_id}`}>
              <div className="flex items-start justify-between gap-2">
                <div><div className="font-semibold">{r.request_id}</div><div className="text-sm text-slate-600">{requestedLabel(r)}</div></div>
                <StatusBadges r={r} />
              </div>
              <div className="text-xs text-slate-500">{fmtD(r.approved_from || r.from_date)} → {fmtD(r.approved_to_date || r.to_date)}{r.fulfillment?.main_asset && ` · Supplied: ${r.fulfillment.main_asset.asset_id}`}</div>
              <div className="flex flex-wrap gap-1">{actions(r, 'm-')}</div>
            </div>
          ))}
        </div>
        <Table className="hidden md:table">
          <TableHeader><TableRow><TableHead>Request ID</TableHead><TableHead>Requested Asset</TableHead><TableHead>From Date</TableHead><TableHead>To Date</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Action</TableHead></TableRow></TableHeader>
          <TableBody>
            {loading && <TableRow><TableCell colSpan={6} className="text-center text-slate-400 py-8">Loading…</TableCell></TableRow>}
            {!loading && shown.length === 0 && <TableRow><TableCell colSpan={6} className="text-center text-slate-400 py-8">No asset requests yet.</TableCell></TableRow>}
            {shown.map((r) => (
              <TableRow key={r.id} data-testid={`my-request-${r.request_id}`}>
                <TableCell className="font-medium">{r.request_id}</TableCell>
                <TableCell className="text-sm">{requestedLabel(r)}{r.fulfillment?.main_asset && <div className="text-xs text-slate-500">Supplied: {r.fulfillment.main_asset.asset_id}</div>}</TableCell>
                <TableCell className="text-sm">{fmtD(r.approved_from || r.from_date)}</TableCell>
                <TableCell className="text-sm">{fmtD(r.approved_to_date || r.to_date)}</TableCell>
                <TableCell><StatusBadges r={r} /></TableCell>
                <TableCell className="text-right whitespace-nowrap">{actions(r)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent></Card>
      {form && <RequestForm headers={headers} initial={form.id ? form : null} onClose={() => setForm(null)} onSaved={() => { setForm(null); load(); }} />}
      {ext && <ExtensionForm r={ext} headers={headers} onClose={() => setExt(null)} onSaved={() => { setExt(null); load(); }} />}
      {view && (
        <Dialog open onOpenChange={(o) => !o && setView(null)}>
          <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto" data-testid="my-request-details-dialog">
            <DialogHeader><DialogTitle>Request Details</DialogTitle></DialogHeader>
            <RequestDetails r={view.request} history={view.history} />
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}
