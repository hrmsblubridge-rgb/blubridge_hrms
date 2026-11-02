import { useEffect, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Layers, Laptop, PackagePlus, CheckCircle2, AlertCircle, CalendarDays } from 'lucide-react';
import { Textarea } from '../ui/textarea';
import { Dialog, DialogContent, DialogTitle } from '../ui/dialog';
import { DatePicker } from '../ui/date-picker';
import { API, todayIST, fmtD, errMsg, SearchableSelect, FieldLabel, EmptyAssets, btnPrimary, btnSecondary } from './shared';

const ModeTabs = ({ mode, setMode }) => (
  <div className="grid grid-cols-2 gap-1 p-1 bg-slate-100/80 rounded-xl border border-slate-200/60" role="tablist">
    {[['type', 'Request by asset type', Layers], ['existing', 'Select an existing asset', Laptop]].map(([k, l, Icon]) => (
      <button key={k} type="button" role="tab" aria-selected={mode === k} onClick={() => setMode(k)} data-testid={`mode-${k}`}
        className={`flex items-center justify-center gap-2 py-2 px-3 text-xs rounded-lg transition-colors ${mode === k
          ? 'bg-white text-[#063c88] font-semibold shadow-sm border border-slate-200/80' : 'text-slate-600 font-medium hover:text-slate-900'}`}>
        <Icon className="w-4 h-4" />{l}
      </button>
    ))}
  </div>
);

const Availability = ({ count }) => (
  <div className="mt-2" data-testid="asset-availability">
    {count > 0 ? (
      <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-medium bg-emerald-50 text-emerald-700 border border-emerald-200/60">
        <CheckCircle2 className="w-3.5 h-3.5" />{count} available in inventory
      </span>
    ) : (
      <span className="inline-flex items-start gap-1 px-2.5 py-1 rounded-xl text-xs font-medium bg-amber-50 text-amber-800 border border-amber-200/60">
        <AlertCircle className="w-3.5 h-3.5 mt-px shrink-0" />Not available right now — you can still request it; IT will arrange one.
      </span>
    )}
  </div>
);

export const RequestForm = ({ headers, initial, onClose, onSaved }) => {
  const [opts, setOpts] = useState({ asset_types: [], assets: [], available_by_type: {} });
  const [mode, setMode] = useState(initial?.requested?.mode || 'type');
  const [assetType, setAssetType] = useState(initial?.requested?.asset_type || '');
  const [assetId, setAssetId] = useState(initial?.requested?.asset_id || '');
  const [from, setFrom] = useState(initial?.from_date || '');
  const [to, setTo] = useState(initial?.to_date || '');
  const [reason, setReason] = useState(initial?.reason || '');
  const [saving, setSaving] = useState(false);
  useEffect(() => { axios.get(`${API}/employee/asset-requests/options`, { headers }).then((r) => setOpts(r.data)).catch(() => toast.error('Could not load asset options')); }, [headers]);
  const days = from && to && to >= from ? Math.round((new Date(to) - new Date(from)) / 86400000) + 1 : null;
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
      <DialogContent className="max-w-lg p-0 gap-0 bg-[#fffdf7] rounded-2xl overflow-hidden" data-testid="asset-request-form">
        <div className="px-6 pt-6 pb-4 border-b border-slate-200/80 flex items-start gap-3">
          <span className="w-10 h-10 rounded-xl bg-[#063c88]/10 text-[#063c88] grid place-items-center shrink-0"><PackagePlus className="w-5 h-5" /></span>
          <div>
            <DialogTitle className="text-xl font-bold font-['Outfit'] text-slate-900">{initial ? `Edit ${initial.request_id}` : 'New Asset Request'}</DialogTitle>
            <p className="text-xs text-slate-500 mt-0.5">Tell IT what you need and for how long. You can edit or cancel while it's pending.</p>
          </div>
        </div>
        <div className="px-6 py-5 space-y-5 max-h-[65vh] overflow-y-auto">
          <ModeTabs mode={mode} setMode={setMode} />
          {mode === 'type' ? (
            <div>
              <FieldLabel>Asset type *</FieldLabel>
              <SearchableSelect testId="asset-type-select" value={assetType} onChange={setAssetType} placeholder="Choose a type, e.g. Laptop"
                options={opts.asset_types.map((t) => ({ value: t, label: t, hint: opts.available_by_type[t] ? `${opts.available_by_type[t]} available` : 'None in stock' }))} />
              {assetType && <Availability count={opts.available_by_type[assetType] || 0} />}
            </div>
          ) : (
            <div>
              <FieldLabel hint={opts.assets.length ? `${opts.assets.length} listed` : undefined}>Asset *</FieldLabel>
              <SearchableSelect testId="asset-select" value={assetId} onChange={setAssetId} placeholder="Search by name, model or asset ID"
                options={opts.assets.map((a) => ({ value: a.asset_id, label: `${[a.brand, a.model || a.name].filter(Boolean).join(' ') || a.category} · ${a.asset_id}`, hint: `${a.category} · ${a.availability}` }))}
                empty={(close) => (
                  <EmptyAssets testId="asset-select-empty" title="No assets to choose from"
                    text="Nothing is assigned to you or free right now. Request by asset type instead and IT will arrange one."
                    action="Request by asset type" onAction={() => { close(); setMode('type'); }} />
                )} />
            </div>
          )}
          <div>
            <FieldLabel hint={days ? `${days} day${days > 1 ? 's' : ''}` : undefined}>Period *</FieldLabel>
            <div className="grid grid-cols-2 gap-3 p-3 rounded-xl border border-slate-200 bg-white/60">
              <div><div className="text-[11px] text-slate-500 mb-1">From</div><DatePicker value={from} onChange={setFrom} min={todayIST()} data-testid="from-date" /></div>
              <div><div className="text-[11px] text-slate-500 mb-1">To</div><DatePicker value={to} onChange={setTo} min={from || todayIST()} data-testid="to-date" /></div>
            </div>
            {from && to && to < from && <div className="text-xs text-red-600 font-medium mt-1">To Date must be on or after From Date.</div>}
            {days && <div className="text-xs text-slate-500 mt-1 flex items-center gap-1"><CalendarDays className="w-3.5 h-3.5" />{fmtD(from)} → {fmtD(to)}</div>}
          </div>
          <div>
            <FieldLabel hint={`${reason.length}/1000`}>Reason *</FieldLabel>
            <Textarea value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} rows={3} placeholder="e.g. Working from home for a client project"
              className="rounded-xl border-slate-200 bg-white/60" data-testid="reason-input" />
          </div>
        </div>
        <div className="px-6 py-4 border-t border-slate-200/80 bg-slate-50/60 flex justify-end gap-2">
          <button type="button" className={btnSecondary} onClick={onClose} data-testid="close-request-form">Close</button>
          <button type="button" className={btnPrimary} onClick={submit} disabled={saving} data-testid="submit-request-btn">{saving ? 'Saving…' : initial ? 'Save Changes' : 'Submit Request'}</button>
        </div>
      </DialogContent>
    </Dialog>
  );
};
