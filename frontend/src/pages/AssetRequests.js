import { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { ClipboardList, Eye, Search, Inbox, Hourglass, CalendarClock, Handshake, AlertTriangle, CheckCircle2, XCircle, Undo2, CalendarDays } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Dialog, DialogContent, DialogTitle } from '../components/ui/dialog';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../components/ui/table';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../components/ui/select';
import { API, fmtD, errMsg, StatusBadges, requestedLabel, RequestDetails, LifecycleStepper } from '../components/asset-request/shared';
import { FulfillmentEditor, ReasonDialog, DatesDialog, HandoverDialog, ReturnDialog, ExtensionReview } from '../components/asset-request/AdminActions';

const QUEUES = [['', 'All'], ['pending_approvals', 'Pending Approvals'], ['pending_extensions', 'Pending Extensions'], ['awaiting_handover', 'Awaiting Handover'], ['overdue', 'Overdue']];
const STATUSES = ['All', 'Pending', 'Approved', 'Rejected', 'Handed Over', 'Returned', 'Cancelled'];
const QUEUE_ICONS = { all: Inbox, pending_approvals: Hourglass, pending_extensions: CalendarClock, awaiting_handover: Handshake, overdue: AlertTriangle };
const openBtn = 'inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-[#063c88] bg-[#063c88]/10 hover:bg-[#063c88]/15 rounded-lg transition-colors disabled:opacity-40';

const CustodyChange = ({ r, act }) => {
  const [label, setLabel] = useState('');
  const live = (r.fulfillment?.items || []).filter((i) => i.status === 'Handed Over');
  const remarks = () => window.prompt('Remarks for this custody change (required)') || '';
  return (
    <div className="bg-[#fffdf7] rounded-xl border border-slate-200/80 p-4 space-y-3 text-sm" data-testid="custody-change">
      <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">Custody changes after handover</div>
      <div className="flex gap-2">
        <Input placeholder="Hand over an extra accessory (e.g. Charger)" value={label} onChange={(e) => setLabel(e.target.value)} className="rounded-lg" data-testid="custody-add-label" />
        <button type="button" className={openBtn} disabled={!label.trim()} data-testid="custody-add-btn"
          onClick={() => { const rm = remarks(); if (rm) act('custody-change', { action: 'add_item', item: { item_type: 'accessory', label, quantity: 1 }, remarks: rm }).then(() => setLabel('')); }}>Add</button>
      </div>
      {live.map((i) => (
        <div key={i.id} className="flex items-center justify-between px-2.5 py-1.5 rounded-lg bg-slate-50 border border-slate-100">
          <span>{i.label} <span className="text-xs text-slate-500">{i.asset_id || `× ${i.quantity}`}</span></span>
          <button type="button" className="text-xs font-medium text-slate-600 hover:text-[#063c88]" data-testid={`custody-return-${i.label}`}
            onClick={() => { const rm = remarks(); if (rm) act('custody-change', { action: 'return_item', item_id: i.id, outcome: 'Returned', remarks: rm }); }}>Take back early</button>
        </div>
      ))}
    </div>
  );
};

const AdminDetails = ({ id, headers, onClose, onChanged }) => {
  const [data, setData] = useState(null);
  const [dlg, setDlg] = useState(null);
  const load = useCallback(() => axios.get(`${API}/asset-requests/${id}`, { headers }).then((x) => setData(x.data)).catch(() => toast.error('Could not load the request')), [id, headers]);
  useEffect(() => { load(); }, [load]);
  const act = async (path, body, msg) => {
    try {
      await axios[path === 'dates' ? 'put' : 'post'](`${API}/asset-requests/${id}/${path}`, body, { headers });
      toast.success(msg || 'Saved'); setDlg(null); await load(); onChanged();
    } catch (e) { toast.error(errMsg(e, 'Action failed')); }
  };
  if (!data) return null;
  const r = data.request;
  const preparable = ['Pending', 'Approved'].includes(r.status);
  const hasMain = !!r.fulfillment?.main_asset;
  const act2 = 'inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors';
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-6xl max-h-[92vh] overflow-y-auto p-0 gap-0 bg-[#efede5] rounded-2xl [&>*]:min-w-0 [&>button.absolute]:z-30" data-testid="admin-request-dialog">
        <div className="sticky top-0 z-20 bg-[#fffdf7] px-4 sm:px-6 py-4 border-b border-slate-200/80 space-y-3">
          <div className="flex flex-wrap items-center gap-3 pr-8">
            <DialogTitle className="font-['JetBrains_Mono'] text-lg font-semibold text-[#0b1f3b]">{r.request_id}</DialogTitle>
            <StatusBadges r={r} />
            <span className="text-sm text-slate-600">{r.employee?.full_name} · {requestedLabel(r)}</span>
            <div className="flex flex-wrap gap-2 ml-auto" data-testid="admin-actions">
              {r.status === 'Pending' && <>
                <button type="button" className={`${act2} text-white bg-[#063c88] hover:bg-[#052d66] shadow-sm`} onClick={() => setDlg('approve')} data-testid="approve-btn">
                  <CheckCircle2 className="w-4 h-4" />{hasMain ? 'Approve' : 'Approve (conditional)'}</button>
                <button type="button" className={`${act2} text-red-700 bg-red-50 hover:bg-red-100 border border-red-200`} onClick={() => setDlg('reject')} data-testid="reject-btn">
                  <XCircle className="w-4 h-4" />Reject</button>
              </>}
              {r.status === 'Approved' && <button type="button" disabled={!hasMain} className={`${act2} text-white bg-[#063c88] hover:bg-[#052d66] disabled:opacity-40 disabled:cursor-not-allowed`} onClick={() => setDlg('handover')} data-testid="handover-btn">
                <Handshake className="w-4 h-4" />Record Handover</button>}
              {r.status === 'Handed Over' && <button type="button" className={`${act2} text-white bg-emerald-700 hover:bg-emerald-800`} onClick={() => setDlg('return')} data-testid="return-btn">
                <Undo2 className="w-4 h-4" />Confirm Return</button>}
              {['Pending', 'Approved', 'Handed Over'].includes(r.status) && <button type="button" className={`${act2} text-slate-700 bg-slate-100 hover:bg-slate-200 border border-slate-200`} onClick={() => setDlg('dates')} data-testid="dates-btn">
                <CalendarDays className="w-4 h-4" />Change Dates</button>}
            </div>
          </div>
          <LifecycleStepper r={r} />
        </div>
        <div className="p-4 sm:p-6 space-y-4">
          {data.employee_status && data.employee_status !== 'Active' && <div className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-xl p-3">Employee is {data.employee_status} — arrange the return of any assets held.</div>}
          {r.status === 'Approved' && !hasMain && <div className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-xl p-3">Conditional approval — link the actual asset below before handover.</div>}
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            <div className="lg:col-span-5 space-y-4 min-w-0">
              <ExtensionReview r={r} onApprove={(e) => setDlg({ ext: e, mode: 'approve' })} onReject={(e) => setDlg({ ext: e, mode: 'reject' })} />
              {preparable && <FulfillmentEditor key={`${r.rev}`} r={r} headers={headers} onSaved={() => { load(); onChanged(); }} />}
              {r.status === 'Handed Over' && <CustodyChange r={r} act={(p, b) => act(p, b, 'Custody updated')} />}
              {!preparable && r.status !== 'Handed Over' && !r.extension_pending && <div className="text-sm text-slate-500 bg-[#fffdf7] rounded-xl border border-slate-200/80 p-4">This request is closed — no further actions. The full record is shown here.</div>}
            </div>
            <div className="lg:col-span-7 min-w-0"><RequestDetails r={r} history={data.history} components={data.components} hideHeader /></div>
          </div>
        </div>
        {dlg === 'approve' && <ReasonDialog title={`Approve ${r.request_id}`} label="Approval remarks" required={false} testId="approve-dialog"
          extra={!r.fulfillment?.main_asset && <p className="text-xs text-amber-700">No asset linked yet — this is a conditional approval; handover stays blocked until an asset is linked.</p>}
          onClose={() => setDlg(null)} onSubmit={(t) => act('approve', { remarks: t }, 'Request approved')} />}
        {dlg === 'reject' && <ReasonDialog title={`Reject ${r.request_id}`} label="Rejection reason" testId="reject-dialog" onClose={() => setDlg(null)} onSubmit={(t) => act('reject', { reason: t }, 'Request rejected')} />}
        {dlg === 'dates' && <DatesDialog r={r} onClose={() => setDlg(null)} onSubmit={(b) => act('dates', b, 'Dates updated')} />}
        {dlg === 'handover' && <HandoverDialog r={r} onClose={() => setDlg(null)} onSubmit={(b) => act('handover', b, 'Handover recorded')} />}
        {dlg === 'return' && <ReturnDialog r={r} onClose={() => setDlg(null)} onSubmit={(b) => act('return', b, 'Return confirmed')} />}
        {dlg?.ext && dlg.mode === 'approve' && <ReasonDialog title={`Approve extension to ${fmtD(dlg.ext.requested_to_date)}`} label="Remarks" required={false} testId="ext-approve-dialog"
          onClose={() => setDlg(null)} onSubmit={(t) => act(`extensions/${dlg.ext.seq}/approve`, { remarks: t }, 'Extension approved')} />}
        {dlg?.ext && dlg.mode === 'reject' && <ReasonDialog title="Reject extension" label="Rejection reason" testId="ext-reject-dialog"
          onClose={() => setDlg(null)} onSubmit={(t) => act(`extensions/${dlg.ext.seq}/reject`, { reason: t }, 'Extension rejected')} />}
      </DialogContent>
    </Dialog>
  );
};

export default function AssetRequests() {
  const { token } = useAuth();
  const headers = useMemo(() => ({ Authorization: `Bearer ${token}` }), [token]);
  const [res, setRes] = useState({ items: [], total: 0, counts: {}, teams: [], asset_types: [] });
  const [f, setF] = useState({ queue: '', status: 'All', team: 'All', asset_type: 'All', search: '', page: 1 });
  const [openId, setOpenId] = useState(null);
  const [loading, setLoading] = useState(true);
  const load = useCallback(() => {
    setLoading(true);
    axios.get(`${API}/asset-requests`, { headers, params: { ...f, page_size: 25 } }).then((x) => setRes(x.data))
      .catch((e) => toast.error(errMsg(e, 'Could not load asset requests'))).finally(() => setLoading(false));
  }, [headers, f]);
  useEffect(() => { load(); }, [load]);
  const set = (patch) => setF({ ...f, ...patch, page: 1 });
  const pages = Math.max(1, Math.ceil(res.total / 25));
  return (
    <div className="space-y-6" data-testid="asset-requests-admin-page">
      <div className="flex flex-col md:flex-row md:items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl sm:text-3xl font-bold font-['Outfit'] text-[#0b1f3b] tracking-tight flex items-center gap-2.5">
            <span className="w-10 h-10 rounded-xl bg-[#063c88] text-white grid place-items-center"><ClipboardList className="w-5 h-5" /></span>Asset Request
          </h1>
          <p className="text-sm text-slate-600 mt-1">Prepare, approve, hand over and receive back requested company assets.</p>
        </div>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3" data-testid="queue-chips">
        {QUEUES.map(([k, l]) => {
          const Icon = QUEUE_ICONS[k || 'all'];
          const active = f.queue === k;
          const n = k ? res.counts[k] : (active ? res.total : null);
          return (
            <button key={k || 'all'} type="button" onClick={() => set({ queue: k })} data-testid={`queue-${k || 'all'}`}
              className={`text-left p-3.5 rounded-xl border bg-[#fffdf7] shadow-sm transition-all hover:shadow-md hover:-translate-y-0.5 ${active ? 'border-[#063c88] ring-2 ring-[#063c88]/15' : 'border-slate-200/80'}`}>
              <div className="flex items-center justify-between">
                <span className={`text-xs font-medium ${active ? 'text-[#063c88]' : 'text-slate-500'}`}>{l}</span>
                <Icon className={`w-4 h-4 ${k === 'overdue' && n ? 'text-red-600' : active ? 'text-[#063c88]' : 'text-slate-400'}`} />
              </div>
              <div className={`text-2xl font-bold font-['Outfit'] mt-1 ${k === 'overdue' && n ? 'text-red-700' : 'text-slate-900'}`}>{n ?? '—'}</div>
            </button>
          );
        })}
      </div>
      <div className="bg-[#fffdf7] rounded-2xl border border-slate-200/80 shadow-sm overflow-hidden">
        <div className="p-3 border-b border-slate-200/80 flex flex-wrap gap-2 items-center">
          <div className="relative w-full sm:w-72">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <Input placeholder="Search request, employee, asset…" value={f.search} onChange={(e) => set({ search: e.target.value })} className="pl-9 rounded-lg bg-slate-50/50 border-slate-200" data-testid="requests-search" />
          </div>
          {[['status', STATUSES, 'All statuses'], ['team', ['All', ...res.teams], 'All teams'], ['asset_type', ['All', ...res.asset_types], 'All asset types']].map(([k, list, allLabel]) => (
            <Select key={k} value={f[k]} onValueChange={(v) => set({ [k]: v })}>
              <SelectTrigger className="w-full sm:w-44 rounded-lg bg-slate-50/50 border-slate-200" data-testid={`filter-${k}`}><SelectValue /></SelectTrigger>
              <SelectContent>{list.map((x) => <SelectItem key={x} value={x}>{x === 'All' ? allLabel : x}</SelectItem>)}</SelectContent>
            </Select>
          ))}
          <span className="text-xs text-slate-500 sm:ml-auto">{res.total} request{res.total === 1 ? '' : 's'}</span>
        </div>
        <div className="md:hidden divide-y" data-testid="requests-cards">
          {!loading && res.items.length === 0 && <div className="text-center text-slate-400 py-8 text-sm">No asset requests found.</div>}
          {res.items.map((r) => (
            <div key={r.id} className="p-4 space-y-2" data-testid={`request-card-${r.request_id}`}>
              <div className="flex items-start justify-between gap-2">
                <div><div className="font-['JetBrains_Mono'] text-sm font-semibold text-[#0b1f3b]">{r.request_id}</div><div className="text-sm font-medium text-slate-900">{r.employee?.full_name} <span className="text-xs font-normal text-slate-400">{r.employee?.team || ''}</span></div></div>
                <StatusBadges r={r} />
              </div>
              <div className="text-xs text-slate-500">{requestedLabel(r)} · {fmtD(r.approved_from || r.from_date)} → {fmtD(r.approved_to_date || r.to_date)}</div>
              <button type="button" className={`${openBtn} w-full justify-center`} onClick={() => setOpenId(r.id)} data-testid={`m-open-${r.request_id}`}><Eye className="w-4 h-4" />Open</button>
            </div>
          ))}
        </div>
        <Table className="hidden md:table">
          <TableHeader className="bg-slate-50/80"><TableRow className="text-[11px] uppercase tracking-wider"><TableHead>Request ID</TableHead><TableHead>Employee Name</TableHead><TableHead>Team</TableHead><TableHead>Requested Asset</TableHead><TableHead>From Date</TableHead><TableHead>To Date</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Action</TableHead></TableRow></TableHeader>
          <TableBody>
            {loading && <TableRow><TableCell colSpan={8} className="text-center text-slate-400 py-8">Loading…</TableCell></TableRow>}
            {!loading && res.items.length === 0 && <TableRow><TableCell colSpan={8} className="text-center text-slate-400 py-12">No asset requests found.</TableCell></TableRow>}
            {res.items.map((r) => (
              <TableRow key={r.id} data-testid={`request-row-${r.request_id}`} onClick={() => setOpenId(r.id)}
                className={`cursor-pointer hover:bg-slate-50/80 border-slate-100 ${r.overdue ? 'bg-red-50/40' : ''}`}>
                <TableCell className="font-['JetBrains_Mono'] text-xs font-semibold text-[#0b1f3b]">{r.request_id}</TableCell>
                <TableCell><div className="font-medium text-slate-900">{r.employee?.full_name}</div><div className="text-xs text-slate-400">{r.employee?.emp_code}</div></TableCell>
                <TableCell className="text-sm text-slate-600">{r.employee?.team || '—'}</TableCell>
                <TableCell className="text-sm">{requestedLabel(r)}{r.fulfillment?.main_asset && <div className="text-xs text-slate-500">Supplied: <span className="font-['JetBrains_Mono']">{r.fulfillment.main_asset.asset_id}</span></div>}</TableCell>
                <TableCell className="text-sm text-slate-600">{fmtD(r.approved_from || r.from_date)}</TableCell>
                <TableCell className="text-sm text-slate-600">{fmtD(r.approved_to_date || r.to_date)}</TableCell>
                <TableCell><StatusBadges r={r} /></TableCell>
                <TableCell className="text-right"><button type="button" className={openBtn} onClick={(e) => { e.stopPropagation(); setOpenId(r.id); }} data-testid={`open-${r.request_id}`}><Eye className="w-4 h-4" />Open</button></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        {pages > 1 && (
          <div className="flex items-center justify-end gap-2 p-3 border-t border-slate-200/80 text-sm">
            <button type="button" className={openBtn} disabled={f.page <= 1} onClick={() => setF({ ...f, page: f.page - 1 })} data-testid="page-prev">Previous</button>
            <span className="text-slate-600">Page {f.page} of {pages}</span>
            <button type="button" className={openBtn} disabled={f.page >= pages} onClick={() => setF({ ...f, page: f.page + 1 })} data-testid="page-next">Next</button>
          </div>
        )}
      </div>
      {openId && <AdminDetails id={openId} headers={headers} onClose={() => setOpenId(null)} onChanged={load} />}
    </div>
  );
}
