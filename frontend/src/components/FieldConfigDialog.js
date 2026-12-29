import { useState, useEffect } from 'react';
import { Plus, Trash2, ArrowUp, ArrowDown, Loader2, RotateCcw } from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Badge } from './ui/badge';
import { Checkbox } from './ui/checkbox';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './ui/select';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from './ui/dialog';

const TYPE_LABELS = {
  text: 'Single-line Text', textarea: 'Multiline Text', number: 'Number', email: 'Email',
  phone: 'Phone Number', date: 'Date', dropdown: 'Dropdown', checkbox: 'Checkbox',
};
const uid = () => `opt_${Math.random().toString(36).slice(2, 10)}`;

/** Add / Edit field configuration. Everything stays unsaved until Save succeeds:
 *  Cancel or a failed save leaves the stored configuration untouched. */
export const FieldConfigDialog = ({ open, field, types = [], nextOrder = 1, onClose, onSave, busy }) => {
  const isEdit = !!field;
  const [form, setForm] = useState({ label: '', type: 'text', required: false, order: 1, active: true });
  const [options, setOptions] = useState([]);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setError('');
    setForm({
      label: field?.label || '',
      type: field?.type || 'text',
      required: !!field?.required,
      order: field?.order ?? nextOrder,
      active: field ? field.active !== false && !field.archived : true,
    });
    setOptions((field?.options || []).map((o) => ({ ...o })));
  }, [open, field, nextOrder]);

  const protectedField = field?.access === 'sensitive';
  const needsOptions = form.type === 'dropdown' || form.type === 'checkbox';
  const live = options.filter((o) => !o.archived);

  const setOpt = (i, patch) => setOptions((prev) => prev.map((o, idx) => (idx === i ? { ...o, ...patch } : o)));
  const move = (i, dir) => setOptions((prev) => {
    const next = [...prev];
    const j = i + dir;
    if (j < 0 || j >= next.length) return prev;
    [next[i], next[j]] = [next[j], next[i]];
    return next.map((o, idx) => ({ ...o, order: idx + 1 }));
  });
  const removeOpt = (i) => setOptions((prev) => {
    const o = prev[i];
    // An option that employees may already have selected is archived, never destroyed;
    // one that was only just added can be dropped outright.
    if (o.id && !String(o.id).startsWith('opt_')) return prev.map((x, idx) => (idx === i ? { ...x, archived: true } : x));
    return prev.filter((_, idx) => idx !== i);
  });

  const submit = () => {
    setError('');
    if (!form.label.trim()) { setError('A field label is required.'); return; }
    if (needsOptions) {
      const labels = live.map((o) => (o.label || '').trim().replace(/\s+/g, ' '));
      if (form.type === 'dropdown' && labels.length === 0) {
        setError('A dropdown needs at least one option.'); return;
      }
      if (labels.some((l) => !l)) { setError('An option cannot be blank.'); return; }
      const seen = new Set();
      for (const l of labels) {
        if (seen.has(l.toLowerCase())) { setError(`'${l}' is listed more than once.`); return; }
        seen.add(l.toLowerCase());
      }
    }
    onSave({
      label: form.label.trim(),
      type: form.type,
      required: form.required,
      order: Number(form.order) || 1,
      active: form.active,
      // Options are always sent, so a type switched away from Dropdown keeps them for reuse.
      options: options.length ? options.map((o, i) => ({ ...o, order: i + 1 })) : undefined,
      ...(isEdit ? { config_version: field.config_version } : {}),
    }, setError);
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="bg-[#fffdf7] rounded-2xl max-w-2xl max-h-[88vh] overflow-y-auto"
        data-testid="field-config-dialog">
        <DialogHeader>
          <DialogTitle style={{ fontFamily: 'Outfit' }}>
            {isEdit ? 'Edit Field' : 'Add Field'}
          </DialogTitle>
          <DialogDescription>
            {isEdit
              ? 'Changing the configuration never changes information employees have already submitted.'
              : 'The new field appears on the Additional Employee Information form straight away.'}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          {protectedField && (
            <div className="rounded-lg border border-rose-200 bg-rose-50/60 p-3 text-[11px] text-rose-800"
              data-testid="field-protected-note">
              This is a protected field. Its label and display order can be changed; its type,
              mandatory status and encryption cannot.
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div className="sm:col-span-2">
              <Label className="text-sm font-medium text-slate-700">Field Label</Label>
              <Input value={form.label} onChange={(e) => setForm({ ...form, label: e.target.value })}
                className="mt-1.5 rounded-lg" data-testid="field-label-input" />
            </div>
            <div>
              <Label className="text-sm font-medium text-slate-700">Field Type</Label>
              <Select value={form.type} onValueChange={(v) => setForm({ ...form, type: v })}
                disabled={protectedField}>
                <SelectTrigger className="mt-1.5 rounded-lg" data-testid="field-type-select">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(types.length ? types : Object.keys(TYPE_LABELS)).map((t) => (
                    <SelectItem key={t} value={t}>{TYPE_LABELS[t] || t}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-sm font-medium text-slate-700">Display Order</Label>
              <Input type="number" min="1" value={form.order}
                onChange={(e) => setForm({ ...form, order: e.target.value })}
                className="mt-1.5 rounded-lg" data-testid="field-order-input" />
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <Checkbox checked={form.required} disabled={protectedField}
                onCheckedChange={(v) => setForm({ ...form, required: !!v })}
                data-testid="field-required-checkbox" /> Mandatory
            </label>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <Checkbox checked={form.active} disabled={protectedField}
                onCheckedChange={(v) => setForm({ ...form, active: !!v })}
                data-testid="field-active-checkbox" /> Shown on the form
            </label>
          </div>

          {needsOptions && (
            <div className="rounded-xl border border-slate-200 bg-white/60 p-4" data-testid="configure-options">
              <div className="flex items-center justify-between mb-3">
                <div>
                  <h4 className="text-sm font-semibold text-slate-800">Configure Options</h4>
                  <p className="text-[11px] text-slate-500">
                    {form.type === 'dropdown'
                      ? 'Employees choose one of these options.'
                      : 'Employees can tick one or more of these options.'}
                  </p>
                </div>
                <Button size="sm" variant="outline" className="rounded-lg h-8"
                  onClick={() => setOptions((p) => [...p, { id: uid(), label: '', order: p.length + 1, archived: false }])}
                  data-testid="add-option-btn"><Plus className="w-3.5 h-3.5 mr-1" /> Add Option</Button>
              </div>
              <div className="space-y-2">
                {options.length === 0 && (
                  <p className="text-xs text-slate-400" data-testid="options-empty">
                    No options yet — add the first one.
                  </p>
                )}
                {options.map((o, i) => (
                  <div key={o.id || i} className="flex items-center gap-2" data-testid={`option-row-${i}`}>
                    <Input value={o.label} disabled={o.archived}
                      onChange={(e) => setOpt(i, { label: e.target.value })}
                      className="rounded-lg h-9 flex-1" placeholder="Option value"
                      data-testid={`option-input-${i}`} />
                    {o.archived
                      ? (
                        <>
                          <Badge className="bg-slate-100 text-slate-500 border-slate-200 text-[10px]">Removed</Badge>
                          <Button size="sm" variant="ghost" className="rounded-lg h-9 px-2"
                            onClick={() => setOpt(i, { archived: false })}
                            data-testid={`option-restore-${i}`}><RotateCcw className="w-3.5 h-3.5" /></Button>
                        </>
                      ) : (
                        <>
                          <Button size="sm" variant="ghost" className="rounded-lg h-9 px-2"
                            onClick={() => move(i, -1)} data-testid={`option-up-${i}`}>
                            <ArrowUp className="w-3.5 h-3.5" /></Button>
                          <Button size="sm" variant="ghost" className="rounded-lg h-9 px-2"
                            onClick={() => move(i, 1)} data-testid={`option-down-${i}`}>
                            <ArrowDown className="w-3.5 h-3.5" /></Button>
                          <Button size="sm" variant="ghost" className="rounded-lg h-9 px-2 text-rose-600"
                            onClick={() => removeOpt(i)} data-testid={`option-remove-${i}`}>
                            <Trash2 className="w-3.5 h-3.5" /></Button>
                        </>
                      )}
                  </div>
                ))}
              </div>
              {options.some((o) => o.archived) && (
                <p className="text-[11px] text-slate-500 mt-3">
                  A removed option disappears from the form but stays on record, so employees who
                  already chose it keep their answer.
                </p>
              )}
            </div>
          )}

          {!needsOptions && options.length > 0 && (
            <p className="text-[11px] text-slate-500" data-testid="options-retained-note">
              {options.length} previously configured option{options.length > 1 ? 's are' : ' is'} kept
              on this field and will be available again if you switch back to Dropdown or Checkbox.
            </p>
          )}

          {error && (
            <p className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg p-2"
              data-testid="field-config-error">{error}</p>
          )}

          <div className="flex gap-2 justify-end">
            <Button variant="outline" className="rounded-lg" onClick={onClose} disabled={busy}
              data-testid="field-cancel-btn">Cancel</Button>
            <Button className="rounded-lg bg-[#063c88] hover:bg-[#052e68]" onClick={submit} disabled={busy}
              data-testid="field-save-btn">
              {busy && <Loader2 className="w-4 h-4 animate-spin mr-2" />}
              {isEdit ? 'Save Changes' : 'Add Field'}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
};
