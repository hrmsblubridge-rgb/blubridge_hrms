import { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import { Award, BellRing, CheckCircle2, RefreshCw, ShieldAlert, UserX } from 'lucide-react';
import { Button } from './ui/button';
import { Badge } from './ui/badge';
import { Input } from './ui/input';
import { Textarea } from './ui/textarea';
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from './ui/table';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from './ui/dialog';
import { toast } from 'sonner';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const SECTIONS = [
  { key: 'individual', label: 'Individual Awards', icon: Award },
  { key: 'team', label: 'Team Awards', icon: Award },
  { key: 'alerts', label: 'Unsafe Flag Alerts', icon: ShieldAlert },
  { key: 'noshow', label: 'No Show Review', icon: UserX },
  { key: 'history', label: 'Approval History', icon: CheckCircle2 },
];

export const StarAwardsTab = ({ month, authHeaders }) => {
  const [section, setSection] = useState('individual');
  const [awards, setAwards] = useState({ individual: [], team: [], summary: {}, catalogue: {} });
  const [alerts, setAlerts] = useState([]);
  const [noshow, setNoshow] = useState([]);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [approve, setApprove] = useState(null);
  const [amount, setAmount] = useState('');
  const [note, setNote] = useState('');
  const [verify, setVerify] = useState(null);
  const [nsSearch, setNsSearch] = useState('');
  const [nsPendingOnly, setNsPendingOnly] = useState(true);
  const [ack, setAck] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const params = { month };
      const [a, al, ns, h] = await Promise.all([
        axios.get(`${API}/brsf/v2/awards`, { headers: authHeaders, params }),
        axios.get(`${API}/brsf/v2/alerts`, { headers: authHeaders, params }),
        axios.get(`${API}/brsf/v2/no-show`, { headers: authHeaders, params }),
        axios.get(`${API}/brsf/v2/awards/history`, { headers: authHeaders, params }),
      ]);
      setAwards(a.data);
      setAlerts(al.data.alerts || []);
      setNoshow(ns.data.rows || []);
      setHistory(h.data.history || []);
    } catch (e) {
      setError(e?.response?.data?.detail || 'Could not load the recognition data');
    }
    setLoading(false);
  }, [month, authHeaders]);

  useEffect(() => { load(); }, [load]);

  const submitApproval = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const r = await axios.post(`${API}/brsf/v2/awards/approve`, {
        month, scope: approve.scope, award_key: approve.award_key,
        subject_id: approve.subject_id, subject: approve.subject, period: approve.period,
        evidence: approve.evidence, eligible: approve.eligible,
        amount: amount === '' ? undefined : amount, note,
      }, { headers: authHeaders });
      toast.success(r.data.message);
      setApprove(null); setAmount(''); setNote('');
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || 'Could not approve the award'); }
    setBusy(false);
  };

  const submitVerify = async (decision) => {
    if (busy) return;
    setBusy(true);
    try {
      const r = await axios.post(`${API}/brsf/v2/no-show/verify`, {
        month, employee_id: verify.employee_id, date: verify.date, decision, note,
      }, { headers: authHeaders });
      toast.success(r.data.message);
      setVerify(null); setNote('');
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || 'Could not record the decision'); }
    setBusy(false);
  };

  const submitAck = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await axios.post(`${API}/brsf/v2/alerts/acknowledge`, {
        month, employee_id: ack.employee_id, rule: ack.rule, action_taken: note,
      }, { headers: authHeaders });
      toast.success('Escalation acknowledged');
      setAck(null); setNote('');
      load();
    } catch (e) { toast.error(e?.response?.data?.detail || 'Could not acknowledge'); }
    setBusy(false);
  };

  if (error) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-8 text-center" data-testid="awards-notice">
        <ShieldAlert className="w-6 h-6 text-amber-500 mx-auto mb-2" />
        <p className="text-sm text-slate-700">{error}</p>
      </div>
    );
  }

  const s = awards.summary || {};
  const nsq = nsSearch.trim().toLowerCase();
  const noshowRows = noshow.filter((r) => (!nsPendingOnly || !r.decision)
    && (!nsq || `${r.employee} ${r.custom_employee_id} ${r.date}`.toLowerCase().includes(nsq)));
  const candidates = section === 'individual' ? awards.individual || [] : awards.team || [];

  return (
    <div className="space-y-4" data-testid="star-awards-tab">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1 bg-slate-100 rounded-lg p-1">
          {SECTIONS.map((x) => (
            <button key={x.key} onClick={() => setSection(x.key)}
              className={`px-3 py-1.5 rounded-md text-sm transition-colors ${section === x.key ? 'bg-white shadow-sm text-slate-900' : 'text-slate-600 hover:text-slate-900'}`}
              data-testid={`awards-section-${x.key}`}>
              <x.icon className="w-3.5 h-3.5 inline mr-1.5" />{x.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="outline" data-testid="awards-summary-eligible">
            Eligible: {(s.individual_eligible || 0) + (s.team_eligible || 0)}
          </Badge>
          <Badge variant="outline" data-testid="awards-summary-approved">
            Approved: {(s.individual_approved || 0) + (s.team_approved || 0)}
          </Badge>
          <Badge variant="outline" data-testid="awards-summary-alerts">
            <BellRing className="w-3 h-3 mr-1" />Alerts: {alerts.length}
          </Badge>
          <Button variant="outline" size="sm" onClick={load} disabled={loading} data-testid="awards-refresh-btn">
            <RefreshCw className={`w-4 h-4 mr-1 ${loading ? 'animate-spin' : ''}`} />Refresh
          </Button>
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200 overflow-hidden">
        {(section === 'individual' || section === 'team') && (
          <Table>
            <TableHeader><TableRow>
              <TableHead>{section === 'individual' ? 'Employee' : 'Team'}</TableHead>
              <TableHead>Award</TableHead><TableHead>Reward</TableHead>
              <TableHead>Period</TableHead><TableHead>Evidence</TableHead>
              <TableHead>Status</TableHead><TableHead className="text-right">Action</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {candidates.length === 0 && (
                <TableRow><TableCell colSpan={7} className="text-center text-sm text-slate-500 py-8">
                  No candidate for this month
                </TableCell></TableRow>
              )}
              {candidates.map((r, i) => (
                <TableRow key={`${r.award_key}-${r.subject_id}-${i}`} data-testid={`award-row-${r.award_key}-${r.subject_id}`}>
                  <TableCell className="text-sm">
                    {section === 'individual' ? `${r.custom_employee_id || ''} · ${r.subject}` : r.subject}
                  </TableCell>
                  <TableCell className="text-sm">{r.award}</TableCell>
                  <TableCell className="text-xs text-slate-600">{r.reward}</TableCell>
                  <TableCell className="text-xs">{r.period || r.month}</TableCell>
                  <TableCell className="text-xs text-slate-600 max-w-xs">
                    {r.evidence}
                    {r.review_note && <div className="text-amber-700 mt-0.5">Review: {r.review_note}</div>}
                  </TableCell>
                  <TableCell className="text-xs">
                    {r.approved ? <Badge className="bg-emerald-100 text-emerald-800 border-emerald-200">Approved</Badge>
                      : r.eligible ? <Badge className="bg-blue-100 text-blue-800 border-blue-200">Eligible</Badge>
                        : <Badge variant="outline">Not eligible</Badge>}
                    {r.tied && <div className="text-amber-700 mt-0.5">Tie — review</div>}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button size="sm" variant="outline" disabled={r.approved}
                      onClick={() => { setApprove(r); setAmount(''); setNote(''); }}
                      data-testid={`award-approve-${r.award_key}-${r.subject_id}`}>
                      {r.approved ? 'Recorded' : 'Approve'}
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        {section === 'alerts' && (
          <Table>
            <TableHeader><TableRow>
              <TableHead>Employee</TableHead><TableHead>Threshold</TableHead><TableHead>Window</TableHead>
              <TableHead>Flags</TableHead><TableHead>Recommended Action</TableHead>
              <TableHead className="text-right">Action</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {alerts.length === 0 && (
                <TableRow><TableCell colSpan={6} className="text-center text-sm text-slate-500 py-8">
                  No escalation threshold reached
                </TableCell></TableRow>
              )}
              {alerts.map((a) => (
                <TableRow key={`${a.employee_id}-${a.rule}`} data-testid={`alert-row-${a.rule}-${a.employee_id}`}>
                  <TableCell className="text-sm">{a.custom_employee_id} · {a.employee}</TableCell>
                  <TableCell className="text-xs">{a.threshold}</TableCell>
                  <TableCell className="text-xs">{a.window}</TableCell>
                  <TableCell className="text-xs">
                    {a.flag_count}
                    <div className="text-slate-500">{a.events.map((e) => `${e.month} ${e.code}`).join(', ')}</div>
                  </TableCell>
                  <TableCell className="text-xs font-medium">{a.action}</TableCell>
                  <TableCell className="text-right">
                    <Button size="sm" variant="outline" disabled={a.acknowledged}
                      onClick={() => { setAck(a); setNote(''); }}
                      data-testid={`alert-ack-${a.rule}-${a.employee_id}`}>
                      {a.acknowledged ? 'Acknowledged' : 'Acknowledge'}
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}

        {section === 'noshow' && (
          <>
          <div className="flex flex-wrap items-center gap-2 px-3 py-2 border-b border-slate-200 bg-slate-50">
            <Input className="w-56 h-8" placeholder="Search employee or date"
              value={nsSearch} onChange={(e) => setNsSearch(e.target.value)}
              data-testid="noshow-search-input" />
            <label className="text-xs text-slate-600 flex items-center gap-1.5">
              <input type="checkbox" checked={nsPendingOnly}
                onChange={(e) => setNsPendingOnly(e.target.checked)}
                data-testid="noshow-pending-toggle" />
              Pending verification only
            </label>
            <span className="text-xs text-slate-500" data-testid="noshow-count">
              {noshowRows.length} of {noshow.length} date(s)
            </span>
          </div>
          <Table>
            <TableHeader><TableRow>
              <TableHead>Employee</TableHead><TableHead>Date</TableHead><TableHead>Detected</TableHead>
              <TableHead>Reason</TableHead><TableHead>Decision</TableHead>
              <TableHead className="text-right">Action</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {noshowRows.length === 0 && (
                <TableRow><TableCell colSpan={6} className="text-center text-sm text-slate-500 py-8">
                  No possible No Show detected for this month
                </TableCell></TableRow>
              )}
              {noshowRows.map((r) => (
                <TableRow key={`${r.employee_id}-${r.date}`} data-testid={`noshow-row-${r.employee_id}-${r.date}`}>
                  <TableCell className="text-sm">{r.custom_employee_id} · {r.employee}</TableCell>
                  <TableCell className="text-xs">{r.date}</TableCell>
                  <TableCell className="text-xs">{r.checked_at}</TableCell>
                  <TableCell className="text-xs text-slate-600">{r.reason}</TableCell>
                  <TableCell className="text-xs">
                    {r.decision
                      ? <Badge className={r.decision === 'unreachable' ? 'bg-red-100 text-red-800 border-red-200' : 'bg-emerald-100 text-emerald-800 border-emerald-200'}>
                        {r.decision === 'unreachable' ? 'Verified No Show (-3)' : 'Cleared'}
                      </Badge>
                      : <Badge variant="outline">Pending verification</Badge>}
                  </TableCell>
                  <TableCell className="text-right">
                    <Button size="sm" variant="outline" disabled={!!r.decision}
                      onClick={() => { setVerify(r); setNote(''); }}
                      data-testid={`noshow-verify-${r.employee_id}-${r.date}`}>
                      {r.decision ? 'Verified' : 'Verify'}
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </>
        )}

        {section === 'history' && (
          <Table>
            <TableHeader><TableRow>
              <TableHead>Subject</TableHead><TableHead>Award</TableHead><TableHead>Scope</TableHead>
              <TableHead>Period</TableHead><TableHead>Amount</TableHead>
              <TableHead>Approved By</TableHead><TableHead>Approved At</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {history.length === 0 && (
                <TableRow><TableCell colSpan={7} className="text-center text-sm text-slate-500 py-8">
                  No award approved for this month yet
                </TableCell></TableRow>
              )}
              {history.map((h) => (
                <TableRow key={h.id} data-testid={`award-history-${h.id}`}>
                  <TableCell className="text-sm">{h.subject}</TableCell>
                  <TableCell className="text-sm">{h.award}</TableCell>
                  <TableCell className="text-xs capitalize">{h.scope}</TableCell>
                  <TableCell className="text-xs">{h.period}</TableCell>
                  <TableCell className="text-xs">{h.amount != null ? `₹${Number(h.amount).toLocaleString('en-IN')}` : '—'}</TableCell>
                  <TableCell className="text-xs">{h.approved_by}</TableCell>
                  <TableCell className="text-xs">{(h.approved_at || '').replace('T', ' ').slice(0, 16)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      <Dialog open={!!approve} onOpenChange={(o) => !o && setApprove(null)}>
        <DialogContent data-testid="award-approve-dialog">
          <DialogHeader>
            <DialogTitle>{approve?.award}</DialogTitle>
            <DialogDescription>
              {approve?.subject} · {approve?.period || approve?.month} — {approve?.reward}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <p className="text-xs text-slate-600">{approve?.evidence}</p>
            {approve?.review_note && (
              <p className="text-xs text-amber-700">Review: {approve.review_note}</p>
            )}
            {approve && !approve.eligible && (
              <p className="text-xs text-amber-700">
                This candidate is not automatically eligible — approving records a manual verification.
              </p>
            )}
            {approve?.award_key === 'research_publish' && (
              <div>
                <label className="text-xs font-medium text-slate-700">Management-approved amount (INR)</label>
                <Input value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="e.g. 15000"
                  data-testid="award-amount-input" />
              </div>
            )}
            <div>
              <label className="text-xs font-medium text-slate-700">Approval note (optional)</label>
              <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2}
                data-testid="award-note-input" />
            </div>
            <p className="text-xs text-slate-500">
              Approval records the award and its history only — no voucher, payment or payroll entry is created.
            </p>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setApprove(null)} data-testid="award-cancel-btn">Cancel</Button>
            <Button onClick={submitApproval} disabled={busy} data-testid="award-confirm-btn">
              {busy ? 'Approving…' : 'Approve award'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!verify} onOpenChange={(o) => !o && setVerify(null)}>
        <DialogContent data-testid="noshow-verify-dialog">
          <DialogHeader>
            <DialogTitle>No Show verification — {verify?.date}</DialogTitle>
            <DialogDescription>{verify?.employee} · {verify?.reason}</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <p className="text-xs text-slate-600">
              Confirm only when the employee was genuinely unreachable. A deduction of -3 with the
              Unsafe Flag is recorded under the existing No Show criterion.
            </p>
            <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2}
              placeholder="Verification note" data-testid="noshow-note-input" />
          </div>
          <DialogFooter>
            <Button variant="outline" disabled={busy} onClick={() => submitVerify('reachable')} data-testid="noshow-clear-btn">
              Reachable — clear
            </Button>
            <Button disabled={busy} onClick={() => submitVerify('unreachable')} data-testid="noshow-confirm-btn">
              Verified unreachable (-3)
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!ack} onOpenChange={(o) => !o && setAck(null)}>
        <DialogContent data-testid="alert-ack-dialog">
          <DialogHeader>
            <DialogTitle>{ack?.action}</DialogTitle>
            <DialogDescription>{ack?.employee} · {ack?.threshold} ({ack?.window})</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <p className="text-xs text-slate-600">
              Acknowledging records that HR reviewed this escalation. No letter, employment change,
              payroll change or additional star deduction is applied.
            </p>
            <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2}
              placeholder="Action taken" data-testid="alert-ack-note" />
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAck(null)}>Cancel</Button>
            <Button onClick={submitAck} disabled={busy} data-testid="alert-ack-confirm">Acknowledge</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
};

export default StarAwardsTab;
