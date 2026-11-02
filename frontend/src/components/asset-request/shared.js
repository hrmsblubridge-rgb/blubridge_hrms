import { useState } from 'react';
import { Check, ChevronsUpDown, X } from 'lucide-react';
import { Badge } from '../ui/badge';
import { Button } from '../ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '../ui/popover';
import { Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList } from '../ui/command';

export const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
export const todayIST = () => new Date(Date.now() + 5.5 * 3600 * 1000).toISOString().slice(0, 10);
export const nowTimeIST = () => new Date(Date.now() + 5.5 * 3600 * 1000).toISOString().slice(11, 16);
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export const fmtD = (d) => (d ? `${d.slice(8, 10)}-${MON[Number(d.slice(5, 7)) - 1]}-${d.slice(0, 4)}` : '—');
export const fmtTs = (iso) => {
  if (!iso) return '—';
  if (/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(iso)) return `${fmtD(iso.slice(0, 10))} ${iso.slice(11)}`;
  return new Date(iso).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' });
};
export const errMsg = (e, fb) => {
  const d = e?.response?.data?.detail;
  return typeof d === 'string' ? d : fb;
};

const STATUS_CLS = {
  Pending: 'bg-amber-100 text-amber-800', Approved: 'bg-blue-100 text-blue-800', Rejected: 'bg-red-100 text-red-700',
  'Handed Over': 'bg-indigo-100 text-indigo-800', Returned: 'bg-emerald-100 text-emerald-800', Cancelled: 'bg-slate-200 text-slate-600',
};

export const StatusBadges = ({ r }) => (
  <div className="flex flex-wrap gap-1" data-testid={`status-${r.request_id}`}>
    <Badge className={STATUS_CLS[r.status] || 'bg-slate-100'}>{r.status}</Badge>
    {r.approval?.conditional && r.status === 'Approved' && !r.fulfillment?.main_asset && <Badge variant="outline" className="text-amber-700 border-amber-300">Asset to be linked</Badge>}
    {r.extension_pending && <Badge className="bg-orange-100 text-orange-800">Extension Pending</Badge>}
    {r.overdue && <Badge className="bg-red-600 text-white">Overdue</Badge>}
  </div>
);

export const requestedLabel = (r) => (r.requested?.asset_id ? `${r.requested.asset_label} (${r.requested.asset_id})` : r.requested?.asset_type);

// Searchable dropdown — closes after a pick, shows only the selected value.
export const SearchableSelect = ({ options, value, onChange, placeholder = 'Select…', testId, clearable = true }) => {
  const [open, setOpen] = useState(false);
  const sel = options.find((o) => o.value === value);
  return (
    <div className="flex items-center gap-1">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button variant="outline" role="combobox" className="w-full justify-between font-normal" data-testid={testId}>
            <span className="truncate">{sel ? sel.label : <span className="text-slate-400">{placeholder}</span>}</span>
            <ChevronsUpDown className="w-4 h-4 opacity-50 shrink-0" />
          </Button>
        </PopoverTrigger>
        <PopoverContent className="p-0 w-[--radix-popover-trigger-width] min-w-[280px]" align="start">
          <Command>
            <CommandInput placeholder="Search…" data-testid={`${testId}-search`} />
            <CommandList>
              <CommandEmpty>No matches.</CommandEmpty>
              <CommandGroup>
                {options.map((o) => (
                  <CommandItem key={o.value} value={`${o.label} ${o.value}`} onSelect={() => { onChange(o.value); setOpen(false); }}
                    data-testid={`${testId}-opt-${o.value}`}>
                    <Check className={`w-4 h-4 mr-2 ${value === o.value ? 'opacity-100' : 'opacity-0'}`} />
                    <div className="min-w-0">
                      <div className="truncate">{o.label}</div>
                      {o.hint && <div className="text-[11px] text-slate-500 truncate">{o.hint}</div>}
                    </div>
                  </CommandItem>
                ))}
              </CommandGroup>
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
      {clearable && value && (
        <Button type="button" size="icon" variant="ghost" onClick={() => onChange('')} data-testid={`${testId}-clear`}><X className="w-4 h-4" /></Button>
      )}
    </div>
  );
};

const Section = ({ title, children, testId }) => (
  <div className="border rounded-lg p-3" data-testid={testId}>
    <h4 className="text-xs font-semibold uppercase text-slate-500 mb-2">{title}</h4>
    {children}
  </div>
);
const KV = ({ k, v }) => (
  <div className="text-sm"><span className="text-slate-500">{k}: </span><span className="font-medium text-slate-800">{v || '—'}</span></div>
);
const assetLine = (a) => (a ? `${[a.brand, a.model || a.name].filter(Boolean).join(' ') || a.category} · ${a.asset_id}` : 'Not yet assigned');

export const ItemsList = ({ items }) => (
  !items?.length ? <div className="text-sm text-slate-400">No accessories added.</div> : (
    <ul className="text-sm space-y-1">
      {items.map((i) => (
        <li key={i.id} className="flex flex-wrap gap-2 items-center" data-testid={`item-${i.label}`}>
          <span className="font-medium">{i.label}</span>
          {i.asset_id ? <span className="text-slate-500">{i.asset_id}</span> : <span className="text-slate-500">× {i.quantity}</span>}
          {i.status && <Badge variant="outline">{i.status}</Badge>}
          {i.note && <span className="text-xs text-slate-400">{i.note}</span>}
        </li>
      ))}
    </ul>
  )
);

export const RequestDetails = ({ r, history = [], components = [] }) => {
  const o = r.original_request || {};
  const f = r.fulfillment || {};
  return (
    <div className="space-y-3" data-testid="request-details">
      <div className="flex flex-wrap items-center gap-2"><span className="font-semibold">{r.request_id}</span><StatusBadges r={r} /></div>
      <div className="grid md:grid-cols-2 gap-3">
        <Section title="Employee" testId="details-employee">
          <KV k="Name" v={r.employee?.full_name} /><KV k="Employee ID" v={r.employee?.emp_code} />
          <KV k="Department" v={r.employee?.department} /><KV k="Team" v={r.employee?.team} />
        </Section>
        <Section title="Original Request" testId="details-original">
          <KV k="Requested" v={o.requested?.asset_id ? `${o.requested.asset_label} (${o.requested.asset_id})` : o.requested?.asset_type} />
          <KV k="Period" v={`${fmtD(o.from_date)} → ${fmtD(o.to_date)}`} /><KV k="Reason" v={o.reason} />
          <KV k="Requested At" v={fmtTs(o.requested_at)} />
          {(o.from_date !== r.from_date || o.to_date !== r.to_date) && <KV k="Current requested period" v={`${fmtD(r.from_date)} → ${fmtD(r.to_date)}`} />}
        </Section>
      </div>
      <Section title="IT Fulfilment (supplied items)" testId="details-fulfillment">
        <KV k="Main asset" v={assetLine(f.main_asset)} />
        {f.main_asset && <KV k="Custody" v={f.main_asset.custody_type === 'take_home' ? "Employee's own assigned asset (take-home)" : 'Temporary custody'} />}
        <div className="mt-2"><ItemsList items={f.items} /></div>
        {components.length > 0 && (
          <div className="text-xs text-slate-500 mt-2">Installed components: {components.map((c) => `${c.type} ${[c.brand, c.model, c.capacity].filter(Boolean).join(' ')}`).join(', ')}</div>
        )}
        {f.remarks && <KV k="Remarks" v={f.remarks} />}
      </Section>
      <div className="grid md:grid-cols-2 gap-3">
        <Section title="Approval" testId="details-approval">
          {(r.approvals || []).length === 0 ? <div className="text-sm text-slate-400">{r.rejection ? `Rejected by ${r.rejection.rejected_by} on ${fmtTs(r.rejection.rejected_at)} — ${r.rejection.reason}` : 'Not approved yet.'}</div> :
            r.approvals.map((a) => (
              <div key={a.seq} className="text-sm border-b last:border-0 py-1">
                <span className="font-medium capitalize">{a.type}</span>{a.conditional ? ' (conditional)' : ''} · {a.approved_by} · {fmtTs(a.approved_at)}
                <div className="text-xs text-slate-500">{a.approved_from ? `${fmtD(a.approved_from)} → ` : 'Return date → '}{fmtD(a.approved_to_date)}{a.remarks ? ` · ${a.remarks}` : ''}</div>
              </div>
            ))}
          {r.approved_to_date && <KV k="Current approved return date" v={fmtD(r.approved_to_date)} />}
        </Section>
        <Section title="Handover" testId="details-handover">
          {!r.handover ? <div className="text-sm text-slate-400">Not handed over yet.</div> : (
            <><KV k="Handed over" v={fmtTs(r.handover.at)} /><KV k="By" v={r.handover.by} />
              <KV k="Asset condition" v={r.handover.asset_condition} /><KV k="Accessory condition" v={r.handover.accessory_condition} />
              <KV k="Remarks" v={r.handover.remarks} /></>
          )}
        </Section>
      </div>
      <Section title="Extension History" testId="details-extensions">
        {(r.extensions || []).length === 0 ? <div className="text-sm text-slate-400">No extensions requested.</div> : (
          <table className="w-full text-xs">
            <thead className="text-slate-500"><tr><th className="text-left py-1">#</th><th className="text-left">From → Requested</th><th className="text-left">Reason</th><th className="text-left">Status</th><th className="text-left">Reviewed</th></tr></thead>
            <tbody>
              {r.extensions.map((e) => (
                <tr key={e.seq} className="border-t" data-testid={`extension-row-${e.seq}`}>
                  <td className="py-1">{e.seq}</td><td>{fmtD(e.previous_to_date)} → {fmtD(e.requested_to_date)}</td><td>{e.reason}</td>
                  <td><Badge variant="outline">{e.status}</Badge></td><td>{e.reviewed_by ? `${e.reviewed_by} · ${fmtTs(e.reviewed_at)}${e.remarks ? ` · ${e.remarks}` : ''}` : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
      <Section title="Return" testId="details-return">
        {!r.return ? <div className="text-sm text-slate-400">Not returned yet.</div> : (
          <><KV k="Returned" v={fmtTs(r.return.at)} /><KV k="Verified by" v={r.return.verified_by} />
            <KV k="Main asset" v={r.return.main_outcome} /><div className="mt-1"><ItemsList items={r.return.items} /></div>
            {r.return.discrepancies?.length > 0 && <div className="text-sm text-red-700 mt-1" data-testid="return-discrepancies">Missing / damaged: {r.return.discrepancies.map((d) => `${d.item} (${d.outcome})`).join(', ')}</div>}
            <KV k="Remarks" v={r.return.remarks} /></>
        )}
      </Section>
      {history.length > 0 && (
        <Section title="History" testId="details-history">
          <ul className="text-xs space-y-1 max-h-48 overflow-y-auto">
            {history.map((h) => (
              <li key={h.id}><span className="font-medium">{h.action}</span> · {h.by_name} · {fmtTs(h.at)}{h.remarks ? ` — ${h.remarks}` : ''}</li>
            ))}
          </ul>
        </Section>
      )}
    </div>
  );
};
