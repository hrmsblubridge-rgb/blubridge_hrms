import { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { ClipboardList, Eye } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import { Card, CardContent } from '../components/ui/card';
import { Button } from '../components/ui/button';
import { Input } from '../components/ui/input';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '../components/ui/dialog';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '../components/ui/table';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../components/ui/select';
import { API, fmtD, errMsg, StatusBadges, requestedLabel, RequestDetails } from '../components/asset-request/shared';
import { FulfillmentEditor, ReasonDialog, DatesDialog, HandoverDialog, ReturnDialog, ExtensionReview } from '../components/asset-request/AdminActions';

const QUEUES = [['', 'All'], ['pending_approvals', 'Pending Approvals'], ['pending_extensions', 'Pending Extensions'], ['awaiting_handover', 'Awaiting Handover'], ['overdue', 'Overdue']];
const STATUSES = ['All', 'Pending', 'Approved', 'Rejected', 'Handed Over', 'Returned', 'Cancelled'];

const CustodyChange = ({ r, act }) => {
  const [label, setLabel] = useState('');
  const live = (r.fulfillment?.items || []).filter((i) => i.status === 'Handed Over');
  const remarks = () => window.prompt('Remarks for this custody change (required)') || '';
  return (
    <div className="border rounded-lg p-3 space-y-2 text-sm" data-testid="custody-change">
      <div className="font-semibold">Custody changes after handover</div>
      <div className="flex gap-2">
        <Input placeholder="Hand over an extra accessory (e.g. Charger)" value={label} onChange={(e) => setLabel(e.target.value)} data-testid="custody-add-label" />
        <Button size="sm" variant="outline" disabled={!label.trim()} data-testid="custody-add-btn"
          onClick={() => { const rm = remarks(); if (rm) act('custody-change', { action: 'add_item', item: { item_type: 'accessory', label, quantity: 1 }, remarks: rm }).then(() => setLabel('')); }}>Add</Button>
      </div>
      {live.map((i) => (
        <div key={i.id} className="flex items-center justify-between">
          <span>{i.label} {i.asset_id || `× ${i.quantity}`}</span>
          <Button size="sm" variant="ghost" data-testid={`custody-return-${i.label}`}
            onClick={() => { const rm = remarks(); if (rm) act('custody-change', { action: 'return_item', item_id: i.id, outcome: 'Returned', remarks: rm }); }}>Take back early</Button>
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
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-w-4xl max-h-[90vh] overflow-y-auto" data-testid="admin-request-dialog">
        <DialogHeader><DialogTitle>Asset Request {r.request_id}</DialogTitle></DialogHeader>
        {data.employee_status && data.employee_status !== 'Active' && <div className="text-sm text-red-700 bg-red-50 rounded p-2">Employee is {data.employee_status} — arrange the return of any assets held.</div>}
        <div className="flex flex-wrap gap-2" data-testid="admin-actions">
          {r.status === 'Pending' && <>
            <Button size="sm" onClick={() => setDlg('approve')} data-testid="approve-btn">{r.fulfillment?.main_asset ? 'Approve' : 'Approve (conditional)'}</Button>
            <Button size="sm" variant="outline" className="text-red-600" onClick={() => setDlg('reject')} data-testid="reject-btn">Reject</Button>
          </>}
          {r.status === 'Approved' && <Button size="sm" onClick={() => setDlg('handover')} disabled={!r.fulfillment?.main_asset} data-testid="handover-btn">Record Handover</Button>}
          {r.status === 'Handed Over' && <Button size="sm" onClick={() => setDlg('return')} data-testid="return-btn">Confirm Return</Button>}
          {['Pending', 'Approved', 'Handed Over'].includes(r.status) && <Button size="sm" variant="outline" onClick={() => setDlg('dates')} data-testid="dates-btn">Change Dates</Button>}
        </div>
        {r.status === 'Approved' && !r.fulfillment?.main_asset && <div className="text-xs text-amber-700">Conditional approval — link the actual asset before handover.</div>}
        <ExtensionReview r={r} onApprove={(e) => setDlg({ ext: e, mode: 'approve' })} onReject={(e) => setDlg({ ext: e, mode: 'reject' })} />
        {preparable && <FulfillmentEditor key={`${r.rev}`} r={r} headers={headers} onSaved={() => { load(); onChanged(); }} />}
        {r.status === 'Handed Over' && <CustodyChange r={r} act={(p, b) => act(p, b, 'Custody updated')} />}
        <RequestDetails r={r} history={data.history} components={data.components} />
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
      <div>
        <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2"><ClipboardList className="w-6 h-6" />Asset Request</h1>
        <p className="text-sm text-slate-500">Prepare, approve, hand over and receive back requested company assets.</p>
      </div>
      <div className="flex flex-wrap gap-2" data-testid="queue-chips">
        {QUEUES.map(([k, l]) => (
          <button key={k || 'all'} type="button" onClick={() => set({ queue: k })} data-testid={`queue-${k || 'all'}`}
            className={`px-3 py-1.5 rounded-full text-sm border transition-colors ${f.queue === k ? 'bg-slate-900 text-white border-slate-900' : 'bg-white hover:bg-slate-50'}`}>
            {l}{k && res.counts[k] !== undefined ? ` (${res.counts[k]})` : ''}
          </button>
        ))}
      </div>
      <Card><CardContent className="p-0">
        <div className="p-3 border-b flex flex-wrap gap-2">
          <Input placeholder="Search request, employee, asset…" value={f.search} onChange={(e) => set({ search: e.target.value })} className="w-full sm:max-w-xs" data-testid="requests-search" />
          {[['status', STATUSES, 'All statuses'], ['team', ['All', ...res.teams], 'All teams'], ['asset_type', ['All', ...res.asset_types], 'All asset types']].map(([k, list, allLabel]) => (
            <Select key={k} value={f[k]} onValueChange={(v) => set({ [k]: v })}>
              <SelectTrigger className="w-full sm:w-44" data-testid={`filter-${k}`}><SelectValue /></SelectTrigger>
              <SelectContent>{list.map((x) => <SelectItem key={x} value={x}>{x === 'All' ? allLabel : x}</SelectItem>)}</SelectContent>
            </Select>
          ))}
        </div>
        <div className="md:hidden divide-y" data-testid="requests-cards">
          {!loading && res.items.length === 0 && <div className="text-center text-slate-400 py-8 text-sm">No asset requests found.</div>}
          {res.items.map((r) => (
            <div key={r.id} className="p-3 space-y-2" data-testid={`request-card-${r.request_id}`}>
              <div className="flex items-start justify-between gap-2">
                <div><div className="font-semibold">{r.request_id}</div><div className="text-sm">{r.employee?.full_name} <span className="text-xs text-slate-400">{r.employee?.team || ''}</span></div></div>
                <StatusBadges r={r} />
              </div>
              <div className="text-xs text-slate-500">{requestedLabel(r)} · {fmtD(r.approved_from || r.from_date)} → {fmtD(r.approved_to_date || r.to_date)}</div>
              <Button size="sm" variant="outline" className="w-full" onClick={() => setOpenId(r.id)} data-testid={`m-open-${r.request_id}`}><Eye className="w-4 h-4 mr-1" />Open</Button>
            </div>
          ))}
        </div>
        <Table className="hidden md:table">
          <TableHeader><TableRow><TableHead>Request ID</TableHead><TableHead>Employee Name</TableHead><TableHead>Team</TableHead><TableHead>Requested Asset</TableHead><TableHead>From Date</TableHead><TableHead>To Date</TableHead><TableHead>Status</TableHead><TableHead className="text-right">Action</TableHead></TableRow></TableHeader>
          <TableBody>
            {loading && <TableRow><TableCell colSpan={8} className="text-center text-slate-400 py-8">Loading…</TableCell></TableRow>}
            {!loading && res.items.length === 0 && <TableRow><TableCell colSpan={8} className="text-center text-slate-400 py-8">No asset requests found.</TableCell></TableRow>}
            {res.items.map((r) => (
              <TableRow key={r.id} data-testid={`request-row-${r.request_id}`}>
                <TableCell className="font-medium">{r.request_id}</TableCell>
                <TableCell>{r.employee?.full_name}<div className="text-xs text-slate-400">{r.employee?.emp_code}</div></TableCell>
                <TableCell className="text-sm">{r.employee?.team || '—'}</TableCell>
                <TableCell className="text-sm">{requestedLabel(r)}{r.fulfillment?.main_asset && <div className="text-xs text-slate-500">Supplied: {r.fulfillment.main_asset.asset_id}</div>}</TableCell>
                <TableCell className="text-sm">{fmtD(r.approved_from || r.from_date)}</TableCell>
                <TableCell className="text-sm">{fmtD(r.approved_to_date || r.to_date)}</TableCell>
                <TableCell><StatusBadges r={r} /></TableCell>
                <TableCell className="text-right"><Button size="sm" variant="outline" onClick={() => setOpenId(r.id)} data-testid={`open-${r.request_id}`}><Eye className="w-4 h-4 mr-1" />Open</Button></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        {pages > 1 && (
          <div className="flex items-center justify-end gap-2 p-3 border-t text-sm">
            <Button size="sm" variant="outline" disabled={f.page <= 1} onClick={() => setF({ ...f, page: f.page - 1 })} data-testid="page-prev">Previous</Button>
            <span>Page {f.page} of {pages}</span>
            <Button size="sm" variant="outline" disabled={f.page >= pages} onClick={() => setF({ ...f, page: f.page + 1 })} data-testid="page-next">Next</Button>
          </div>
        )}
      </CardContent></Card>
      {openId && <AdminDetails id={openId} headers={headers} onClose={() => setOpenId(null)} onChanged={load} />}
    </div>
  );
}
