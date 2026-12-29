import { useState, useEffect, useCallback, useRef } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { Loader2, Save, Send, ShieldCheck, AlertCircle } from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Textarea } from './ui/textarea';
import { Badge } from './ui/badge';
import { Checkbox } from './ui/checkbox';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { useAuth } from '../contexts/AuthContext';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const TONE = {
  not_submitted: 'bg-slate-100 text-slate-600 border-slate-200',
  draft: 'bg-blue-50 text-blue-700 border-blue-200',
  submitted: 'bg-amber-50 text-amber-700 border-amber-200',
  returned: 'bg-rose-50 text-rose-700 border-rose-200',
  verified: 'bg-emerald-50 text-emerald-700 border-emerald-200',
};

export const DynamicField = ({ field, value, onChange, disabled }) => {
  const common = { disabled, 'data-testid': `ai-field-${field.id}` };
  const options = field.active_options || [];
  const legacy = field.option_based && value && !Array.isArray(value)
    && !options.some((o) => o.id === value);

  if (field.type === 'textarea') {
    return <Textarea value={value || ''} onChange={(e) => onChange(e.target.value)}
      className="mt-1.5 rounded-lg" rows={3} {...common} />;
  }
  if (field.type === 'dropdown') {
    return (
      <>
        <Select value={value || ''} onValueChange={onChange} disabled={disabled}>
          <SelectTrigger className="mt-1.5 rounded-lg" data-testid={`ai-field-${field.id}`}>
            <SelectValue placeholder="Select" />
          </SelectTrigger>
          <SelectContent>
            {options.map((o) => <SelectItem key={o.id} value={o.id}>{o.label}</SelectItem>)}
          </SelectContent>
        </Select>
        {legacy && (
          <p className="text-[11px] text-amber-700 mt-1" data-testid={`ai-legacy-${field.id}`}>
            Previously recorded value: <strong>{String(value)}</strong> — it is kept as it is
            until a new option is chosen.
          </p>
        )}
      </>
    );
  }
  // A checkbox field with configured options is a multi-select group; without options it
  // keeps the existing standalone yes/no behaviour.
  if (field.type === 'checkbox' && options.length > 0) {
    const selected = Array.isArray(value) ? value : (value ? [value] : []);
    const toggle = (id, on) => onChange(on ? [...selected, id] : selected.filter((v) => v !== id));
    const unknown = selected.filter((v) => !options.some((o) => o.id === v));
    return (
      <div className="mt-2 grid grid-cols-1 sm:grid-cols-2 gap-1.5" data-testid={`ai-field-${field.id}`}>
        {options.map((o) => (
          <label key={o.id} className="flex items-center gap-2 text-sm text-slate-700">
            <Checkbox checked={selected.includes(o.id)} disabled={disabled}
              onCheckedChange={(v) => toggle(o.id, !!v)}
              data-testid={`ai-field-${field.id}-${o.id}`} />
            {o.label}
          </label>
        ))}
        {unknown.length > 0 && (
          <p className="text-[11px] text-amber-700 sm:col-span-2" data-testid={`ai-legacy-${field.id}`}>
            Previously recorded: <strong>{unknown.join(', ')}</strong> — kept as recorded.
          </p>
        )}
      </div>
    );
  }
  if (field.type === 'checkbox') {
    return <div className="mt-2"><Checkbox checked={!!value} onCheckedChange={onChange} {...common} /></div>;
  }
  const type = field.type === 'date' ? 'date' : field.type === 'number' ? 'number'
    : field.type === 'email' ? 'email' : 'text';
  return <Input type={type} value={value || ''} onChange={(e) => onChange(e.target.value)}
    className="mt-1.5 rounded-lg" {...common} />;
};

/** Employee-side Additional Employee Information (dynamic, draft + submit). */
export const AdditionalInfoForm = ({ refreshToken = 0 }) => {
  const { getAuthHeaders } = useAuth();
  const [data, setData] = useState(null);
  const [values, setValues] = useState({});
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const dirty = useRef(false);
  const seq = useRef(0);

  // A reload never overwrites what the employee has already typed: only the first
  // load (or a reload right after a save) seeds the inputs.
  const load = useCallback(async (seedValues = true) => {
    const mine = ++seq.current;
    try {
      const r = await axios.get(`${API}/employee/additional-info`, { headers: getAuthHeaders() });
      if (mine !== seq.current) return;
      setData(r.data);
      if (seedValues && !dirty.current) setValues(r.data.values || {});
    } catch { if (mine === seq.current) setData(null); } finally { setLoading(false); }
  }, [getAuthHeaders]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (refreshToken) load(false); }, [refreshToken, load]);

  const save = async (submit) => {
    setBusy(true);
    try {
      const r = await axios.post(`${API}/employee/additional-info`,
        { values, submit }, { headers: getAuthHeaders() });
      setData((d) => ({ ...d, ...r.data }));
      dirty.current = false;
      toast.success(submit ? 'Submitted to HR for verification' : 'Draft saved');
      load();
    } catch (e) {
      toast.error(e.response?.data?.detail || 'Could not save');
    } finally { setBusy(false); }
  };

  if (loading) return <div className="flex justify-center p-8"><Loader2 className="w-5 h-5 animate-spin text-slate-400" /></div>;
  if (!data) return null;

  const locked = ['submitted', 'verified'].includes(data.status);
  const blocked = !data.documents_submitted && data.status === 'not_submitted';

  return (
    <div className="card-premium p-5 sm:p-6 mt-6" data-testid="additional-info-form">
      <div className="flex flex-wrap items-center gap-3 mb-4">
        <div>
          <h3 className="text-base font-semibold text-slate-900" style={{ fontFamily: 'Outfit' }}>
            Additional Employee Information
          </h3>
          <p className="text-xs text-slate-500">
            Available once your required documents are uploaded. HR verifies it before onboarding is complete.
          </p>
        </div>
        <Badge className={`${TONE[data.status]} text-[11px] ml-auto`} data-testid="ai-status-badge">
          {data.status_label}
        </Badge>
      </div>

      {blocked && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-xs text-amber-800" data-testid="ai-documents-pending">
          <AlertCircle className="w-4 h-4 mt-0.5" />
          Upload your required documents first — including the Passport-size Photograph.
          Pending: {(data.pending_documents || []).join(', ')}
        </div>
      )}

      {data.status === 'returned' && data.returned_reason && (
        <div className="rounded-lg border border-rose-200 bg-rose-50/60 p-3 text-xs text-rose-800 mb-4" data-testid="ai-returned-reason">
          <strong>Returned by HR:</strong> {data.returned_reason}
        </div>
      )}
      {data.status === 'verified' && (
        <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50/60 p-3 text-xs text-emerald-800 mb-4" data-testid="ai-verified-note">
          <ShieldCheck className="w-4 h-4" /> Verified by {data.verified_by_name || 'HR'} — this information is now part of your profile.
        </div>
      )}

      {!blocked && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            {(data.fields || []).map((f) => (
              <div key={f.id} className={f.type === 'textarea' ? 'sm:col-span-2' : ''}>
                <Label className="text-sm font-medium text-slate-700">
                  {f.label}{f.required && <span className="text-red-500"> *</span>}
                  {f.access === 'sensitive' && <span className="text-[10px] text-slate-400 ml-1">(encrypted)</span>}
                </Label>
                <DynamicField field={f} value={values[f.id]} disabled={locked}
                  onChange={(v) => { dirty.current = true; setValues((s) => ({ ...s, [f.id]: v })); }} />
              </div>
            ))}
          </div>
          {!locked && (
            <div className="flex flex-wrap gap-3 mt-5">
              <Button variant="outline" className="rounded-lg" disabled={busy}
                onClick={() => save(false)} data-testid="ai-save-draft">
                <Save className="w-4 h-4 mr-2" /> Save Draft
              </Button>
              <Button className="rounded-lg bg-[#063c88] hover:bg-[#052e68]" disabled={busy}
                onClick={() => save(true)} data-testid="ai-submit">
                <Send className="w-4 h-4 mr-2" /> Submit to HR
              </Button>
            </div>
          )}
          {locked && (
            <p className="text-xs text-slate-500 mt-4" data-testid="ai-locked-note">
              This submission is with HR. It becomes editable again only if HR returns it for correction.
            </p>
          )}
        </>
      )}
    </div>
  );
};
