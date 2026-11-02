import { useEffect, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Trash2, Plus } from 'lucide-react';
import { Input } from '../ui/input';
import { Textarea } from '../ui/textarea';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '../ui/dialog';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../ui/select';
import { DatePicker } from '../ui/date-picker';
import { API, todayIST, nowTimeIST, fmtD, errMsg, SearchableSelect, EmptyAssets } from './shared';

const BTN_V = {
  default: 'text-white bg-[#063c88] hover:bg-[#052d66] shadow-sm shadow-[#063c88]/20',
  outline: 'text-slate-700 bg-slate-100 hover:bg-slate-200/80 border border-slate-200/70',
  ghost: 'text-slate-600 hover:bg-slate-100',
  link: 'text-[#063c88] hover:underline px-0',
};
// Module-scoped button styling (avoids the theme's amber outline hover).
const Button = ({ variant = 'default', size, className = '', ...p }) => (
  <button type="button" {...p}
    className={`inline-flex items-center justify-center gap-1 whitespace-nowrap font-semibold rounded-lg transition-colors disabled:opacity-40 disabled:cursor-not-allowed ${size === 'icon' ? 'p-2' : size === 'sm' ? 'px-3 py-1.5 text-xs' : 'px-4 py-2 text-sm'} ${BTN_V[variant]} ${className}`} />
);

const CONDS = ['New', 'Good', 'Fair', 'Poor', 'Damaged'];
const Lbl = ({ children }) => <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-600 mb-1">{children}</label>;

const CondSelect = ({ value, onChange, testId }) => (
  <Select value={value || ''} onValueChange={onChange}>
    <SelectTrigger data-testid={testId}><SelectValue placeholder="Condition" /></SelectTrigger>
    <SelectContent>{CONDS.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
  </Select>
);

const assetOpt = (a) => ({ value: a.asset_id, label: `${[a.brand, a.model || a.name].filter(Boolean).join(' ') || a.category} · ${a.asset_id}`,
  hint: `${a.category} · ${a.availability}${a.conflicts?.length ? ` · reserved on ${a.conflicts.map((c) => c.request_id).join(', ')}` : ''}` });

// ---------- Prepare fulfilment: main asset + accessories ----------
export const FulfillmentEditor = ({ r, headers, onSaved }) => {
  const f = r.fulfillment || {};
  const [opts, setOpts] = useState({ assets: [], accessories: [], categories: [] });
  const [itemOpts, setItemOpts] = useState([]);
  const [main, setMain] = useState(f.main_asset?.asset_id || '');
  const [items, setItems] = useState(f.items || []);
  const [remarks, setRemarks] = useState(f.remarks || '');
  const [reg, setReg] = useState(null);
  useEffect(() => {
    axios.get(`${API}/asset-requests/${r.id}/asset-options`, { headers }).then((x) => setOpts(x.data)).catch(() => {});
    axios.get(`${API}/asset-requests/${r.id}/asset-options`, { headers, params: { category: 'All' } }).then((x) => setItemOpts(x.data.assets)).catch(() => {});
  }, [r.id, headers]);
  const setItem = (i, patch) => setItems(items.map((x, j) => (j === i ? { ...x, ...patch } : x)));
  const save = async () => {
    try {
      const res = await axios.put(`${API}/asset-requests/${r.id}/fulfillment`, { main_asset_id: main || null, items, remarks }, { headers });
      toast.success(res.data.status === 'Pending' && r.status === 'Approved' ? 'Saved — the asset changed, so the request needs approval again' : 'Fulfilment saved');
      onSaved();
    } catch (e) { toast.error(errMsg(e, 'Could not save fulfilment')); }
  };
  const register = async () => {
    try {
      await axios.post(`${API}/asset-requests/${r.id}/register-asset`, { ...reg, status: 'In Stock', items, remarks }, { headers });
      toast.success('New asset registered in IT Management and linked');
      setReg(null); onSaved();
    } catch (e) { toast.error(errMsg(e, 'Could not register the asset')); }
  };
  return (
    <div className="bg-[#fffdf7] rounded-xl border border-slate-200/80 p-4 space-y-4 shadow-sm" data-testid="fulfillment-editor">
      <div>
        <h4 className="text-base font-semibold font-['Outfit'] text-slate-900">Prepare Fulfilment</h4>
        <p className="text-xs text-slate-500">Requested: <b className="text-slate-700">{r.requested?.asset_label}</b> — pick or register the actual asset, then add accessories.</p>
      </div>
      <div>
        <Lbl>Main asset ({r.requested?.asset_type})</Lbl>
        <SearchableSelect testId="main-asset-select" value={main} onChange={setMain} placeholder="Select an available asset" options={opts.assets.map(assetOpt)}
          empty={(close) => (
            <EmptyAssets testId="main-asset-empty" title={`No eligible ${r.requested?.asset_type || 'asset'} in inventory`}
              text="Register a new one in IT Management — it will be linked to this request automatically."
              action="Register a new asset" onAction={() => { close(); setReg({ category: r.requested?.asset_type, brand: '', model: '', serial_number: '', name: '' }); }} />
          )} />
        {opts.assets.length === 0 && !reg && <div className="text-xs text-amber-700 mt-1">No eligible {r.requested?.asset_type} in inventory — register a new one below.</div>}
        {!reg ? (
          <Button size="sm" variant="link" className="px-0" onClick={() => setReg({ category: r.requested?.asset_type, brand: '', model: '', serial_number: '', name: '' })} data-testid="register-asset-btn">+ Register a new asset in IT Management</Button>
        ) : (
          <div className="grid grid-cols-2 gap-2 mt-2 rounded-xl border border-[#063c88]/20 p-3 bg-[#063c88]/[0.03]" data-testid="register-asset-form">
            <div className="col-span-2"><Lbl>Category</Lbl>
              <Select value={reg.category} onValueChange={(v) => setReg({ ...reg, category: v })}>
                <SelectTrigger data-testid="register-category"><SelectValue /></SelectTrigger>
                <SelectContent>{opts.categories.map((c) => <SelectItem key={c} value={c}>{c}</SelectItem>)}</SelectContent>
              </Select></div>
            {['name', 'brand', 'model', 'serial_number'].map((k) => (
              <div key={k}><Lbl>{k.replace('_', ' ')}</Lbl><Input value={reg[k]} onChange={(e) => setReg({ ...reg, [k]: e.target.value })} data-testid={`register-${k}`} /></div>
            ))}
            <div className="col-span-2 flex gap-2 justify-end">
              <Button size="sm" variant="outline" onClick={() => setReg(null)}>Cancel</Button>
              <Button size="sm" onClick={register} data-testid="register-asset-save">Register & Link</Button>
            </div>
          </div>
        )}
      </div>
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2"><Lbl>Supplied accessories / additional items</Lbl>
          <div className="flex gap-1">
            <Button size="sm" variant="outline" onClick={() => setItems([...items, { item_type: 'accessory', label: '', quantity: 1 }])} data-testid="add-accessory-btn"><Plus className="w-3 h-3 mr-1" />Accessory</Button>
            <Button size="sm" variant="outline" onClick={() => setItems([...items, { item_type: 'asset', asset_id: '', label: '' }])} data-testid="add-tracked-item-btn"><Plus className="w-3 h-3 mr-1" />Tracked item</Button>
          </div>
        </div>
        {opts.accessories.length > 0 && (
          <div className="flex flex-wrap gap-1">{opts.accessories.filter((a) => !items.some((i) => i.label === a.label)).map((a) => (
            <button key={a.key} type="button" className="text-[11px] px-2 py-0.5 rounded-full border hover:bg-white" onClick={() => setItems([...items, { item_type: 'accessory', label: a.label, quantity: 1 }])} data-testid={`quick-acc-${a.key}`}>+ {a.label}</button>
          ))}</div>
        )}
        {items.map((it, i) => (
          <div key={it.id || i} className="flex gap-2 items-center" data-testid={`fulfil-item-${i}`}>
            {it.item_type === 'asset' ? (
              <div className="flex-1"><SearchableSelect testId={`item-asset-${i}`} value={it.asset_id} clearable={false}
                onChange={(v) => setItem(i, { asset_id: v, label: itemOpts.find((a) => a.asset_id === v)?.category })}
                options={itemOpts.filter((a) => a.asset_id !== main).map(assetOpt)} placeholder="Select tracked asset" /></div>
            ) : (
              <>
                <Input className="flex-1" placeholder="Accessory (e.g. Charger)" value={it.label} onChange={(e) => setItem(i, { label: e.target.value })} data-testid={`item-label-${i}`} />
                <Input className="w-16" type="number" min="1" value={it.quantity} onChange={(e) => setItem(i, { quantity: e.target.value })} data-testid={`item-qty-${i}`} />
              </>
            )}
            <Input className="w-40" placeholder="Note" value={it.note || ''} onChange={(e) => setItem(i, { note: e.target.value })} />
            <Button size="icon" variant="ghost" onClick={() => setItems(items.filter((_, j) => j !== i))} data-testid={`remove-item-${i}`}><Trash2 className="w-4 h-4 text-red-500" /></Button>
          </div>
        ))}
      </div>
      <div><Lbl>Fulfilment remarks</Lbl><Input value={remarks} onChange={(e) => setRemarks(e.target.value)} data-testid="fulfillment-remarks" /></div>
      <div className="flex justify-end"><Button size="sm" onClick={save} data-testid="save-fulfillment-btn">Save Fulfilment</Button></div>
    </div>
  );
};

// ---------- Generic reason / remarks dialog ----------
export const ReasonDialog = ({ title, label, required = true, onSubmit, onClose, testId, extra }) => {
  const [text, setText] = useState('');
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md" data-testid={testId}>
        <DialogHeader><DialogTitle>{title}</DialogTitle></DialogHeader>
        {extra}
        <div><Lbl>{label}{required ? ' *' : ''}</Lbl><Textarea rows={3} value={text} onChange={(e) => setText(e.target.value)} data-testid={`${testId}-input`} /></div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Close</Button>
          <Button onClick={() => (required && !text.trim() ? toast.error(`${label} is required`) : onSubmit(text))} data-testid={`${testId}-submit`}>Confirm</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

export const DatesDialog = ({ r, onSubmit, onClose }) => {
  const approved = !!r.approved_to_date;
  const [from, setFrom] = useState(r.approved_from || r.from_date);
  const [to, setTo] = useState(r.approved_to_date || r.to_date);
  const [reason, setReason] = useState('');
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md" data-testid="dates-dialog">
        <DialogHeader><DialogTitle>Change {approved ? 'Approved' : 'Requested'} Dates</DialogTitle></DialogHeader>
        {approved && <p className="text-xs text-amber-700">To extend the return date, use the extension workflow. Here you can only correct or shorten it.</p>}
        <div className="grid grid-cols-2 gap-2">
          <div><Lbl>From</Lbl><DatePicker value={from} onChange={setFrom} disabled={r.status === 'Handed Over'} data-testid="dates-from" /></div>
          <div><Lbl>To</Lbl><DatePicker value={to} onChange={setTo} max={approved ? r.approved_to_date : undefined} data-testid="dates-to" /></div>
        </div>
        <div><Lbl>Reason *</Lbl><Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} data-testid="dates-reason" /></div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Close</Button>
          <Button onClick={() => (!reason.trim() ? toast.error('Reason is required') : onSubmit({ from_date: from, to_date: to, reason }))} data-testid="dates-submit">Save</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

// ---------- Handover / Return ----------
export const HandoverDialog = ({ r, onSubmit, onClose }) => {
  const [d, setD] = useState({ handover_date: todayIST(), handover_time: nowTimeIST(), asset_condition: r.fulfillment?.main_asset?.condition || 'Good', accessory_condition: 'Good', remarks: '' });
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-md" data-testid="handover-dialog">
        <DialogHeader><DialogTitle>Record Handover — {r.request_id}</DialogTitle></DialogHeader>
        <div className="text-sm">Main asset: <b>{r.fulfillment?.main_asset?.asset_id}</b> · Items: {(r.fulfillment?.items || []).map((i) => i.label).join(', ') || 'none'}</div>
        <div className="grid grid-cols-2 gap-2">
          <div><Lbl>Handover Date *</Lbl><DatePicker value={d.handover_date} onChange={(v) => setD({ ...d, handover_date: v })} max={todayIST()} data-testid="handover-date" /></div>
          <div><Lbl>Handover Time *</Lbl><Input type="time" value={d.handover_time} onChange={(e) => setD({ ...d, handover_time: e.target.value })} data-testid="handover-time" /></div>
          <div><Lbl>Asset condition</Lbl><CondSelect value={d.asset_condition} onChange={(v) => setD({ ...d, asset_condition: v })} testId="handover-asset-condition" /></div>
          <div><Lbl>Accessory condition</Lbl><CondSelect value={d.accessory_condition} onChange={(v) => setD({ ...d, accessory_condition: v })} testId="handover-acc-condition" /></div>
        </div>
        <div><Lbl>Remarks</Lbl><Input value={d.remarks} onChange={(e) => setD({ ...d, remarks: e.target.value })} data-testid="handover-remarks" /></div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Close</Button><Button onClick={() => onSubmit(d)} data-testid="handover-submit">Confirm Handover</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

export const ReturnDialog = ({ r, onSubmit, onClose }) => {
  const live = (r.fulfillment?.items || []).filter((i) => i.status === 'Handed Over');
  const [d, setD] = useState({ return_date: todayIST(), return_time: nowTimeIST(), main_outcome: 'Returned', asset_condition: 'Good', accessory_condition: 'Good', remarks: '' });
  const [out, setOut] = useState(Object.fromEntries(live.map((i) => [i.id, 'Returned'])));
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-lg" data-testid="return-dialog">
        <DialogHeader><DialogTitle>Confirm Return — {r.request_id}</DialogTitle></DialogHeader>
        <div className="grid grid-cols-2 gap-2">
          <div><Lbl>Return Date *</Lbl><DatePicker value={d.return_date} onChange={(v) => setD({ ...d, return_date: v })} max={todayIST()} data-testid="return-date" /></div>
          <div><Lbl>Return Time *</Lbl><Input type="time" value={d.return_time} onChange={(e) => setD({ ...d, return_time: e.target.value })} data-testid="return-time" /></div>
          <div><Lbl>Main asset ({r.fulfillment?.main_asset?.asset_id})</Lbl>
            <Select value={d.main_outcome} onValueChange={(v) => setD({ ...d, main_outcome: v })}>
              <SelectTrigger data-testid="return-main-outcome"><SelectValue /></SelectTrigger>
              <SelectContent><SelectItem value="Returned">Returned</SelectItem><SelectItem value="Damaged">Returned Damaged</SelectItem></SelectContent>
            </Select></div>
          <div><Lbl>Asset condition</Lbl><CondSelect value={d.asset_condition} onChange={(v) => setD({ ...d, asset_condition: v })} testId="return-asset-condition" /></div>
        </div>
        {live.length > 0 && (
          <div className="space-y-1">
            <Lbl>Returned accessories (compared with handover)</Lbl>
            {live.map((i) => (
              <div key={i.id} className="flex items-center justify-between gap-2 text-sm" data-testid={`return-item-${i.label}`}>
                <span>{i.label} {i.asset_id ? `(${i.asset_id})` : `× ${i.quantity}`}</span>
                <Select value={out[i.id]} onValueChange={(v) => setOut({ ...out, [i.id]: v })}>
                  <SelectTrigger className="w-36 h-8" data-testid={`return-outcome-${i.label}`}><SelectValue /></SelectTrigger>
                  <SelectContent>{['Returned', 'Missing', 'Damaged'].map((x) => <SelectItem key={x} value={x}>{x}</SelectItem>)}</SelectContent>
                </Select>
              </div>
            ))}
          </div>
        )}
        <div><Lbl>Remarks</Lbl><Input value={d.remarks} onChange={(e) => setD({ ...d, remarks: e.target.value })} data-testid="return-remarks" /></div>
        <DialogFooter><Button variant="outline" onClick={onClose}>Close</Button>
          <Button onClick={() => onSubmit({ ...d, items: Object.entries(out).map(([item_id, outcome]) => ({ item_id, outcome })) })} data-testid="return-submit">Confirm Return</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

export const ExtensionReview = ({ r, onApprove, onReject }) => {
  const e = (r.extensions || []).find((x) => x.status === 'Pending');
  if (!e) return null;
  return (
    <div className="border border-purple-200 bg-purple-50/70 rounded-xl p-4 text-sm space-y-1.5 shadow-sm" data-testid="extension-review">
      <div className="font-semibold text-purple-800">Extension {e.seq} pending</div>
      <div>Current approved return: <b>{fmtD(e.previous_to_date)}</b> → requested <b>{fmtD(e.requested_to_date)}</b></div>
      <div className="text-slate-600">Reason: {e.reason} · by {e.requested_by}</div>
      <div className="flex gap-2 pt-1">
        <Button size="sm" onClick={() => onApprove(e)} data-testid="extension-approve-btn">Approve Extension</Button>
        <Button size="sm" variant="outline" className="!text-red-700 !bg-red-50 hover:!bg-red-100 !border-red-200" onClick={() => onReject(e)} data-testid="extension-reject-btn">Reject Extension</Button>
      </div>
    </div>
  );
};
