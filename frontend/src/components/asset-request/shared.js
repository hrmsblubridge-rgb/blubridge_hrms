import { useState } from 'react';
import { Check, ChevronsUpDown, X, PackageSearch, CircleDot } from 'lucide-react';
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

export const FieldLabel = ({ children, hint }) => (
  <div className="flex items-baseline justify-between mb-1.5">
    <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-600">{children}</label>
    {hint && <span className="text-[11px] text-slate-400">{hint}</span>}
  </div>
);
export const btnPrimary = 'inline-flex items-center justify-center gap-1.5 px-4 py-2 text-sm font-semibold text-white bg-[#063c88] hover:bg-[#052d66] rounded-xl shadow-md shadow-[#063c88]/20 transition-colors disabled:opacity-50';
export const btnSecondary = 'inline-flex items-center justify-center gap-1.5 px-4 py-2 text-sm font-medium text-slate-700 bg-slate-100 hover:bg-slate-200/80 rounded-xl border border-slate-200/60 transition-colors';

const PILL = 'inline-flex items-center px-2.5 py-0.5 text-[11px] font-semibold rounded-full whitespace-nowrap';
const STATUS_CLS = {
  Pending: 'badge-warning', Approved: 'badge-info', Rejected: 'badge-error',
  'Handed Over': 'bg-indigo-50 text-indigo-700 border border-indigo-200/60', Returned: 'badge-success', Cancelled: 'badge-neutral',
};

export const StatusBadges = ({ r }) => (
  <div className="flex flex-wrap gap-1" data-testid={`status-${r.request_id}`}>
    <span className={`${PILL} ${STATUS_CLS[r.status] || 'badge-neutral'}`}>{r.status}</span>
    {r.approval?.conditional && r.status === 'Approved' && !r.fulfillment?.main_asset && <span className={`${PILL} bg-amber-50 text-amber-700 border border-dashed border-amber-300`}>Asset to be linked</span>}
    {r.extension_pending && <span className={`${PILL} bg-purple-50 text-purple-700 border border-purple-200/60`}>Extension Pending</span>}
    {r.overdue && <span className={`${PILL} bg-red-100 text-red-800 border border-red-300 animate-pulse-soft`}>Overdue</span>}
  </div>
);

export const requestedLabel = (r) => (r.requested?.asset_id ? `${r.requested.asset_label} (${r.requested.asset_id})` : r.requested?.asset_type);

// Searchable dropdown — closes after a pick, shows only the selected value.
export const SearchableSelect = ({ options, value, onChange, placeholder = 'Select…', testId, clearable = true, empty }) => {
  const [open, setOpen] = useState(false);
  const sel = options.find((o) => o.value === value);
  return (
    <div className="flex items-center gap-1">
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button type="button" role="combobox" aria-expanded={open} data-testid={testId}
            className="w-full flex items-center justify-between gap-2 px-3.5 py-2.5 text-sm rounded-xl border border-slate-200 bg-[#fffdf7] text-slate-900 shadow-sm text-left transition-colors hover:border-[#063c88]/40 hover:bg-white focus:outline-none focus:ring-2 focus:ring-[#063c88]/20 focus:border-[#063c88] data-[state=open]:ring-2 data-[state=open]:ring-[#063c88]/20 data-[state=open]:border-[#063c88]">
            <span className="truncate min-w-0">
              {sel ? <><span className="font-medium">{sel.label}</span>{sel.hint && <span className="ml-2 text-xs text-slate-500">{sel.hint}</span>}</> : <span className="text-slate-400">{placeholder}</span>}
            </span>
            <ChevronsUpDown className="w-4 h-4 text-slate-400 shrink-0" />
          </button>
        </PopoverTrigger>
        <PopoverContent className="p-1 w-[--radix-popover-trigger-width] min-w-[280px] bg-[#fffdf7] rounded-xl border border-slate-200/90 shadow-xl" align="start">
          <Command defaultValue={sel ? `${sel.label} ${sel.value} ${sel.hint || ''}` : undefined}
            className="bg-transparent [&_[cmdk-input-wrapper]]:border-slate-100 [&_input]:border-none [&_input]:ring-0 [&_input]:shadow-none [&_input:focus]:ring-0 [&_input:focus]:border-transparent">
            {options.length > 0 && <CommandInput placeholder="Search by name, model or ID…" data-testid={`${testId}-search`} />}
            <CommandList className="max-h-64">
              <CommandEmpty className="p-0">
                {options.length === 0 && empty ? empty(() => setOpen(false)) : <div className="py-6 text-center text-sm text-slate-500">No matches for that search.</div>}
              </CommandEmpty>
              <CommandGroup>
                {options.map((o) => (
                  <CommandItem key={o.value} value={`${o.label} ${o.value} ${o.hint || ''}`} onSelect={() => { onChange(o.value); setOpen(false); }}
                    data-testid={`${testId}-opt-${o.value}`}
                    className="flex items-center gap-2 px-3 py-2.5 rounded-lg cursor-pointer data-[selected=true]:bg-[#063c88]/10 data-[selected=true]:text-[#063c88]">
                    <Check className={`w-4 h-4 shrink-0 text-[#063c88] ${value === o.value ? 'opacity-100' : 'opacity-0'}`} />
                    <div className="min-w-0">
                      <div className="truncate font-medium text-slate-900">{o.label}</div>
                      {o.hint && <div className="text-xs text-slate-500 truncate mt-0.5">{o.hint}</div>}
                    </div>
                  </CommandItem>
                ))}
              </CommandGroup>
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
      {clearable && value && (
        <button type="button" className="p-2 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100" onClick={() => onChange('')} data-testid={`${testId}-clear`}><X className="w-4 h-4" /></button>
      )}
    </div>
  );
};

export const EmptyAssets = ({ title, text, action, onAction, testId }) => (
  <div className="p-5 m-1 text-center flex flex-col items-center gap-2 bg-slate-50/60 rounded-xl border border-dashed border-slate-200" data-testid={testId}>
    <PackageSearch className="w-9 h-9 text-slate-400 bg-slate-100 p-2 rounded-full" />
    <div className="text-sm font-semibold text-slate-800">{title}</div>
    <div className="text-xs text-slate-500 max-w-[260px]">{text}</div>
    {action && (
      <button type="button" onClick={onAction} data-testid={`${testId}-action`}
        className="mt-1 inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-[#063c88] bg-[#063c88]/10 hover:bg-[#063c88]/15 rounded-lg transition-colors">{action}</button>
    )}
  </div>
);

const STEPS = ['Pending', 'Approved', 'Handed Over', 'Returned'];
export const LifecycleStepper = ({ r }) => {
  const closed = ['Rejected', 'Cancelled'].includes(r.status);
  const idx = closed ? 0 : STEPS.indexOf(r.status);
  return (
    <div className="flex items-center gap-2 p-3 bg-slate-50/80 rounded-xl border border-slate-200/60 overflow-x-auto" data-testid="lifecycle-stepper">
      {STEPS.map((s, i) => {
        const done = !closed && i < idx;
        const cur = !closed && i === idx;
        return (
          <div key={s} className="flex items-center gap-2 min-w-fit">
            <span className={`w-6 h-6 rounded-full grid place-items-center text-[11px] font-bold ${done ? 'bg-[#063c88] text-white' : cur ? 'bg-white border-2 border-[#063c88] text-[#063c88]' : 'bg-white border border-slate-300 text-slate-400'}`}>
              {done ? <Check className="w-3.5 h-3.5" /> : i + 1}
            </span>
            <span className={`text-xs ${cur ? 'font-semibold text-[#063c88]' : done ? 'text-slate-700' : 'text-slate-400'}`}>{s}</span>
            {i < STEPS.length - 1 && <span className={`w-8 h-px ${done ? 'bg-[#063c88]' : 'bg-slate-300'}`} />}
          </div>
        );
      })}
      {closed && <span className={`${PILL} ml-auto ${STATUS_CLS[r.status]}`}>{r.status}</span>}
    </div>
  );
};

const Section = ({ title, children, testId, className = '' }) => (
  <div className={`bg-[#fffdf7] rounded-xl border border-slate-200/80 p-4 ${className}`} data-testid={testId}>
    <h4 className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 mb-3">{title}</h4>
    {children}
  </div>
);
const KV = ({ k, v }) => (
  <div className="flex justify-between gap-3 text-sm py-0.5"><span className="text-slate-500 shrink-0">{k}</span><span className="font-medium text-slate-800 text-right">{v || '—'}</span></div>
);
const assetLine = (a) => (a ? `${[a.brand, a.model || a.name].filter(Boolean).join(' ') || a.category} · ${a.asset_id}` : 'Not yet assigned');

export const ItemsList = ({ items }) => (
  !items?.length ? <div className="text-sm text-slate-400">No accessories added.</div> : (
    <ul className="space-y-1.5">
      {items.map((i) => (
        <li key={i.id} className="flex flex-wrap gap-2 items-center text-sm px-2.5 py-1.5 rounded-lg bg-slate-50 border border-slate-100" data-testid={`item-${i.label}`}>
          <span className="font-medium text-slate-800">{i.label}</span>
          {i.asset_id ? <span className="font-['JetBrains_Mono'] text-xs text-slate-500">{i.asset_id}</span> : <span className="text-xs text-slate-500">× {i.quantity}</span>}
          {i.status && <span className={`${PILL} ml-auto ${i.status === 'Missing' || i.status === 'Damaged' ? 'badge-error' : 'badge-neutral'}`}>{i.status}</span>}
          {i.note && <span className="text-xs text-slate-400 w-full">{i.note}</span>}
        </li>
      ))}
    </ul>
  )
);

export const RequestDetails = ({ r, history = [], components = [], hideHeader = false }) => {
  const o = r.original_request || {};
  const f = r.fulfillment || {};
  return (
    <div className="space-y-4 min-w-0" data-testid="request-details">
      {!hideHeader && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-['JetBrains_Mono'] font-semibold text-slate-900">{r.request_id}</span><StatusBadges r={r} />
        </div>
      )}
      {!hideHeader && <LifecycleStepper r={r} />}
      <div className="grid md:grid-cols-2 gap-4">
        <Section title="Employee" testId="details-employee">
          <KV k="Name" v={r.employee?.full_name} /><KV k="Employee ID" v={r.employee?.emp_code} />
          <KV k="Department" v={r.employee?.department} /><KV k="Team" v={r.employee?.team} />
        </Section>
        <Section title="Original Request" testId="details-original">
          <KV k="Requested" v={o.requested?.asset_id ? `${o.requested.asset_label} (${o.requested.asset_id})` : o.requested?.asset_type} />
          <KV k="Period" v={`${fmtD(o.from_date)} → ${fmtD(o.to_date)}`} /><KV k="Reason" v={o.reason} />
          <KV k="Requested at" v={fmtTs(o.requested_at)} />
          {(o.from_date !== r.from_date || o.to_date !== r.to_date) && <KV k="Current requested period" v={`${fmtD(r.from_date)} → ${fmtD(r.to_date)}`} />}
          {r.reason && o.reason && r.reason !== o.reason && <KV k="Current reason" v={r.reason} />}
        </Section>
      </div>
      <Section title="IT Fulfilment · supplied items" testId="details-fulfillment">
        <KV k="Main asset" v={assetLine(f.main_asset)} />
        {f.main_asset && <KV k="Custody" v={f.main_asset.custody_type === 'take_home' ? "Employee's own asset (take-home)" : 'Temporary custody'} />}
        <div className="mt-3"><ItemsList items={f.items} /></div>
        {components.length > 0 && (
          <div className="text-xs text-slate-500 mt-2">Installed components: {components.map((c) => `${c.type} ${[c.brand, c.model, c.capacity].filter(Boolean).join(' ')}`).join(', ')}</div>
        )}
        {f.remarks && <div className="mt-2"><KV k="Remarks" v={f.remarks} /></div>}
      </Section>
      <div className="grid md:grid-cols-2 gap-4">
        <Section title="Approval" testId="details-approval">
          {(r.approvals || []).length === 0 ? <div className="text-sm text-slate-400">{r.rejection ? `Rejected by ${r.rejection.rejected_by} on ${fmtTs(r.rejection.rejected_at)} — ${r.rejection.reason}` : 'Not approved yet.'}</div> :
            r.approvals.map((a) => (
              <div key={a.seq} className="text-sm border-b border-slate-100 last:border-0 py-1.5">
                <span className="font-medium capitalize">{a.type}</span>{a.conditional ? ' (conditional)' : ''} · {a.approved_by}
                <div className="text-xs text-slate-500">{fmtTs(a.approved_at)} · {a.approved_from ? `${fmtD(a.approved_from)} → ` : 'Return date → '}{fmtD(a.approved_to_date)}{a.remarks ? ` · ${a.remarks}` : ''}</div>
              </div>
            ))}
          {r.approved_to_date && <div className="mt-2"><KV k="Current approved return" v={fmtD(r.approved_to_date)} /></div>}
        </Section>
        <Section title="Handover" testId="details-handover">
          {!r.handover ? <div className="text-sm text-slate-400">Not handed over yet.</div> : (
            <><KV k="Handed over" v={fmtTs(r.handover.at)} /><KV k="By" v={r.handover.by} />
              <KV k="Asset condition" v={r.handover.asset_condition} /><KV k="Accessory condition" v={r.handover.accessory_condition} />
              <KV k="Remarks" v={r.handover.remarks} /></>
          )}
        </Section>
      </div>
      <Section title="Extension history" testId="details-extensions">
        {(r.extensions || []).length === 0 ? <div className="text-sm text-slate-400">No extensions requested.</div> : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-slate-500"><tr className="border-b border-slate-100"><th className="text-left py-1.5">#</th><th className="text-left">Return date</th><th className="text-left">Reason</th><th className="text-left">Status</th><th className="text-left">Reviewed</th></tr></thead>
              <tbody>
                {r.extensions.map((e) => (
                  <tr key={e.seq} className="border-b border-slate-100 last:border-0" data-testid={`extension-row-${e.seq}`}>
                    <td className="py-1.5">{e.seq}</td><td>{fmtD(e.previous_to_date)} → {fmtD(e.requested_to_date)}</td><td>{e.reason}</td>
                    <td><span className={`${PILL} ${e.status === 'Approved' ? 'badge-success' : e.status === 'Rejected' ? 'badge-error' : 'badge-warning'}`}>{e.status}</span></td>
                    <td>{e.reviewed_by ? `${e.reviewed_by} · ${fmtTs(e.reviewed_at)}${e.remarks ? ` · ${e.remarks}` : ''}` : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>
      <Section title="Return" testId="details-return">
        {!r.return ? <div className="text-sm text-slate-400">Not returned yet.</div> : (
          <><KV k="Returned" v={fmtTs(r.return.at)} /><KV k="Verified by" v={r.return.verified_by} />
            <KV k="Main asset" v={r.return.main_outcome} /><div className="mt-2"><ItemsList items={r.return.items} /></div>
            {r.return.discrepancies?.length > 0 && <div className="text-sm text-red-700 mt-2" data-testid="return-discrepancies">Missing / damaged: {r.return.discrepancies.map((d) => `${d.item} (${d.outcome})`).join(', ')}</div>}
            <KV k="Remarks" v={r.return.remarks} /></>
        )}
      </Section>
      {history.length > 0 && (
        <Section title="History" testId="details-history">
          <div className="max-h-64 overflow-y-auto pl-3">
          <ol className="relative border-l-2 border-slate-200 ml-2 space-y-3 pl-4">
            {history.map((h) => (
              <li key={h.id} className="relative">
                <CircleDot className="absolute -left-[25px] top-0.5 w-4 h-4 text-[#063c88] bg-[#fffdf7]" />
                <div className="text-sm font-medium text-slate-800">{h.action}</div>
                <div className="text-xs text-slate-500">{h.by_name} · {fmtTs(h.at)}{h.remarks ? ` — ${h.remarks}` : ''}</div>
              </li>
            ))}
          </ol>
          </div>
        </Section>
      )}
    </div>
  );
};
