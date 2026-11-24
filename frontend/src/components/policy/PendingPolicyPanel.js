import { ShieldAlert, Eye, CheckCircle2, Clock } from 'lucide-react';
import { Button } from '../ui/button';
import { formatDate } from '../../lib/dateFormat';

const Row = ({ p, onView }) => (
  <li
    className="flex flex-col sm:flex-row sm:items-center gap-3 bg-white rounded-xl border border-amber-200/70 px-4 py-3"
    data-testid={`pending-policy-${p.id}`}
  >
    <div className="flex-1 min-w-0">
      <p className="text-[14px] font-semibold text-slate-900 truncate">{p.name}</p>
      <p className="text-[12px] text-slate-500 mt-0.5">
        Version {p.version || '1.0'}
        {p.version_published_at ? ` · Published ${formatDate(p.version_published_at)}` : ''}
      </p>
    </div>
    <span
      className={`inline-flex items-center gap-1 text-[11px] font-medium px-2 py-0.5 rounded-full border w-fit ${
        p.viewed ? 'bg-sky-50 text-sky-700 border-sky-200' : 'bg-amber-50 text-amber-700 border-amber-200'
      }`}
      data-testid={`pending-policy-status-${p.id}`}
    >
      {p.viewed ? <CheckCircle2 className="w-3 h-3" /> : <Clock className="w-3 h-3" />}
      {p.viewed ? 'Read · awaiting acknowledgement' : 'Not yet read'}
    </span>
    <div className="flex gap-2">
      <Button size="sm" variant="outline" className="rounded-full h-8" onClick={() => onView(p.id)} data-testid={`pending-policy-view-${p.id}`}>
        <Eye className="w-3.5 h-3.5 mr-1.5" /> Read / View
      </Button>
      <Button
        size="sm"
        className="rounded-full h-8 bg-[#063c88] hover:bg-[#052d66] text-white"
        disabled={!p.viewed}
        onClick={() => {
          const el = document.querySelector(`[data-testid="ack-section-${p.id}"]`);
          if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }}
        data-testid={`pending-policy-ack-${p.id}`}
      >
        Acknowledge
      </Button>
    </div>
  </li>
);

export const PendingPolicyPanel = ({ pending, pendingCount, onView }) => {
  if (!pendingCount) return null;
  return (
    <section className="rounded-2xl border-2 border-amber-200 bg-amber-50/60 p-5" data-testid="pending-policy-panel">
      <div className="flex items-start gap-3 mb-4">
        <div className="w-10 h-10 rounded-xl bg-amber-100 flex items-center justify-center flex-shrink-0">
          <ShieldAlert className="w-5 h-5 text-amber-700" />
        </div>
        <div>
          <h2 className="text-[17px] font-bold text-slate-900" style={{ fontFamily: 'Outfit' }}>
            Pending Policy Acknowledgements
            <span className="ml-2 align-middle text-[12px] font-bold px-2 py-0.5 rounded-full bg-amber-500 text-white" data-testid="pending-policy-count">
              {pendingCount}
            </span>
          </h2>
          <p className="text-[13px] text-slate-600 mt-0.5">
            Policy acknowledgement is required. Read each policy to the end, then acknowledge it. Other HRMS modules unlock once every pending policy is acknowledged.
          </p>
        </div>
      </div>
      <ul className="space-y-2">
        {pending.map((p) => <Row key={p.id} p={p} onView={onView} />)}
      </ul>
    </section>
  );
};

export default PendingPolicyPanel;
