import { ArrowUp, ArrowDown, Trash2, Plus, X } from 'lucide-react';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { Textarea } from '../ui/textarea';

const isLeaveRows = (items) => Array.isArray(items) && items.length > 0 && typeof items[0] === 'object';

export const sectionsProblem = (sections) => {
  if (!Array.isArray(sections) || sections.length === 0) return 'Add at least one section';
  const i = sections.findIndex((s) => !String(s.title || '').trim());
  if (i >= 0) return `Section ${i + 1} needs a title`;
  const j = sections.findIndex((s) => isLeaveRows(s.items) && s.items.some((r) => !String(r.type || '').trim()
    && (String(r.days ?? '').trim() || String(r.description || '').trim())));
  return j >= 0 ? `Section ${j + 1}: every leave row needs a type` : '';
};

const Part = ({ label, onRemove, children, testid }) => (
  <div className="space-y-1.5" data-testid={testid}>
    <div className="flex items-center justify-between">
      <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">{label}</span>
      <button type="button" onClick={onRemove} className="text-[11px] text-slate-400 hover:text-red-600" data-testid={`${testid}-remove`}>Remove</button>
    </div>
    {children}
  </div>
);

const ListEditor = ({ items, onChange, testid }) => (
  <div className="space-y-1.5">
    {items.map((it, i) => (
      <div key={i} className="flex gap-1.5">
        <Textarea rows={1} className="min-h-[36px] text-[13px]" value={it} onChange={(e) => onChange(items.map((x, j) => (j === i ? e.target.value : x)))} data-testid={`${testid}-${i}`} />
        <button type="button" onClick={() => onChange(items.filter((_, j) => j !== i))} className="text-slate-400 hover:text-red-600 px-1" data-testid={`${testid}-${i}-delete`}><X className="w-4 h-4" /></button>
      </div>
    ))}
    <Button type="button" size="sm" variant="ghost" className="h-7 text-[12px]" onClick={() => onChange([...items, ''])} data-testid={`${testid}-add`}>
      <Plus className="w-3.5 h-3.5 mr-1" /> Add bullet
    </Button>
  </div>
);

const LeaveRowsEditor = ({ items, onChange, testid }) => {
  const set = (i, k, v) => onChange(items.map((x, j) => (j === i ? { ...x, [k]: v } : x)));
  return (
    <div className="space-y-1.5">
      {items.map((it, i) => (
        <div key={i} className="grid grid-cols-[1fr_80px_2fr_auto] gap-1.5">
          <Input className="h-8 text-[13px]" placeholder="Type" value={it.type || ''} onChange={(e) => set(i, 'type', e.target.value)} data-testid={`${testid}-${i}-type`} />
          <Input className="h-8 text-[13px]" placeholder="Days" value={it.days ?? ''} onChange={(e) => set(i, 'days', e.target.value)} data-testid={`${testid}-${i}-days`} />
          <Input className="h-8 text-[13px]" placeholder="Description" value={it.description || ''} onChange={(e) => set(i, 'description', e.target.value)} data-testid={`${testid}-${i}-desc`} />
          <button type="button" onClick={() => onChange(items.filter((_, j) => j !== i))} className="text-slate-400 hover:text-red-600 px-1" data-testid={`${testid}-${i}-delete`}><X className="w-4 h-4" /></button>
        </div>
      ))}
      <Button type="button" size="sm" variant="ghost" className="h-7 text-[12px]" onClick={() => onChange([...items, { type: '', days: '', description: '' }])} data-testid={`${testid}-add`}>
        <Plus className="w-3.5 h-3.5 mr-1" /> Add row
      </Button>
    </div>
  );
};

const TableEditor = ({ table, onChange, testid }) => {
  const headers = table.headers || [];
  const rows = table.rows || [];
  const setCell = (ri, ci, v) => onChange({ ...table, rows: rows.map((r, i) => (i === ri ? r.map((c, j) => (j === ci ? v : c)) : r)) });
  const addCol = () => onChange({ ...table, headers: [...headers, ''], rows: rows.map((r) => [...r, '']) });
  const delCol = (ci) => onChange({ ...table, headers: headers.filter((_, j) => j !== ci), rows: rows.map((r) => r.filter((_, j) => j !== ci)) });
  return (
    <div className="overflow-x-auto space-y-1.5">
      <div className="flex gap-1.5">
        {headers.map((h, ci) => (
          <div key={ci} className="flex items-center gap-0.5 min-w-[140px] flex-1">
            <Input className="h-8 text-[12px] font-semibold" placeholder={`Column ${ci + 1}`} value={h} onChange={(e) => onChange({ ...table, headers: headers.map((x, j) => (j === ci ? e.target.value : x)) })} data-testid={`${testid}-h-${ci}`} />
            <button type="button" onClick={() => delCol(ci)} className="text-slate-400 hover:text-red-600" data-testid={`${testid}-h-${ci}-delete`}><X className="w-3.5 h-3.5" /></button>
          </div>
        ))}
        <Button type="button" size="sm" variant="ghost" className="h-8 text-[12px]" onClick={addCol} data-testid={`${testid}-add-col`}><Plus className="w-3.5 h-3.5" /> Col</Button>
      </div>
      {rows.map((r, ri) => (
        <div key={ri} className="flex gap-1.5 items-start">
          {r.map((c, ci) => (
            <Textarea key={ci} rows={1} className="min-h-[34px] text-[12px] min-w-[140px] flex-1" value={c} onChange={(e) => setCell(ri, ci, e.target.value)} data-testid={`${testid}-r-${ri}-${ci}`} />
          ))}
          <button type="button" onClick={() => onChange({ ...table, rows: rows.filter((_, i) => i !== ri) })} className="text-slate-400 hover:text-red-600 pt-2" data-testid={`${testid}-r-${ri}-delete`}><X className="w-4 h-4" /></button>
        </div>
      ))}
      <Button type="button" size="sm" variant="ghost" className="h-7 text-[12px]" onClick={() => onChange({ ...table, rows: [...rows, headers.map(() => '')] })} data-testid={`${testid}-add-row`}>
        <Plus className="w-3.5 h-3.5 mr-1" /> Add row
      </Button>
    </div>
  );
};

const AddParts = ({ section, update, testid }) => {
  const opts = [
    ['text', 'Paragraph', () => update({ text: '' })],
    ['items', 'Bullets', () => update({ items: [''] })],
    ['items', 'Leave rows', () => update({ items: [{ type: '', days: '', description: '' }] })],
    ['table', 'Table', () => update({ table: { headers: ['Column 1', 'Column 2'], rows: [['', '']] } })],
    ['footer', 'Footnote', () => update({ footer: '' })],
  ].filter(([k]) => section[k] === undefined);
  const tid = (k, label) => (label === 'Leave rows' ? `${testid}-add-leave-rows` : `${testid}-add-${k}`);
  if (!opts.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {opts.map(([k, label, fn]) => (
        <Button key={label} type="button" size="sm" variant="outline" className="h-7 text-[11.5px] rounded-full" onClick={fn} data-testid={tid(k, label)}>
          <Plus className="w-3 h-3 mr-1" /> {label}
        </Button>
      ))}
    </div>
  );
};

const SectionCard = ({ section, index, total, onChange, onMove, onDelete, testid }) => {
  const update = (patch) => onChange({ ...section, ...patch });
  const drop = (k) => { const next = { ...section }; delete next[k]; onChange(next); };
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-3 space-y-3" data-testid={testid}>
      <div className="flex items-center gap-2">
        <span className="text-[11px] font-bold text-slate-400 w-6">{index + 1}.</span>
        <Input className={`h-9 font-semibold ${String(section.title || '').trim() ? '' : 'border-red-400 focus-visible:ring-red-300'}`} placeholder="Section title (required)" value={section.title || ''} onChange={(e) => update({ title: e.target.value })} data-testid={`${testid}-title`} />
        <button type="button" disabled={index === 0} onClick={() => onMove(-1)} className="p-1.5 text-slate-500 hover:text-slate-900 disabled:opacity-30" data-testid={`${testid}-up`}><ArrowUp className="w-4 h-4" /></button>
        <button type="button" disabled={index === total - 1} onClick={() => onMove(1)} className="p-1.5 text-slate-500 hover:text-slate-900 disabled:opacity-30" data-testid={`${testid}-down`}><ArrowDown className="w-4 h-4" /></button>
        <button type="button" onClick={onDelete} className="p-1.5 text-slate-400 hover:text-red-600" data-testid={`${testid}-delete`}><Trash2 className="w-4 h-4" /></button>
      </div>
      {!String(section.title || '').trim() && (
        <p className="text-[11.5px] text-red-600 -mt-1.5 ml-8" data-testid={`${testid}-title-error`}>A section title is required.</p>
      )}
      {section.text !== undefined && (
        <Part label="Paragraph" onRemove={() => drop('text')} testid={`${testid}-text`}>
          <Textarea rows={3} className="text-[13px]" value={section.text} onChange={(e) => update({ text: e.target.value })} data-testid={`${testid}-text-input`} />
        </Part>
      )}
      {section.items !== undefined && (
        <Part label={isLeaveRows(section.items) ? 'Rows (type · days · description)' : 'Bullets'} onRemove={() => drop('items')} testid={`${testid}-items`}>
          {isLeaveRows(section.items)
            ? <LeaveRowsEditor items={section.items} onChange={(items) => (items.length ? update({ items }) : drop('items'))} testid={`${testid}-items`} />
            : <ListEditor items={section.items} onChange={(items) => update({ items })} testid={`${testid}-items`} />}
        </Part>
      )}
      {section.table !== undefined && (
        <Part label="Table" onRemove={() => drop('table')} testid={`${testid}-table`}>
          <TableEditor table={section.table || {}} onChange={(table) => update({ table })} testid={`${testid}-table`} />
        </Part>
      )}
      {section.footer !== undefined && (
        <Part label="Footnote" onRemove={() => drop('footer')} testid={`${testid}-footer`}>
          <Input className="h-8 text-[13px]" value={section.footer} onChange={(e) => update({ footer: e.target.value })} data-testid={`${testid}-footer-input`} />
        </Part>
      )}
      <AddParts section={section} update={update} testid={testid} />
    </div>
  );
};

export const SectionEditor = ({ sections, onChange, policyId }) => {
  const move = (i, d) => {
    const next = [...sections];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onChange(next);
  };
  return (
    <div className="space-y-2" data-testid={`section-editor-${policyId}`}>
      {sections.map((s, i) => (
        <SectionCard
          key={i}
          section={s}
          index={i}
          total={sections.length}
          onChange={(v) => onChange(sections.map((x, j) => (j === i ? v : x)))}
          onMove={(d) => move(i, d)}
          onDelete={() => onChange(sections.filter((_, j) => j !== i))}
          testid={`section-${policyId}-${i}`}
        />
      ))}
      <Button type="button" size="sm" variant="outline" className="rounded-full" onClick={() => onChange([...sections, { title: '', text: '' }])} data-testid={`section-add-${policyId}`}>
        <Plus className="w-3.5 h-3.5 mr-1.5" /> Add section
      </Button>
    </div>
  );
};

export default SectionEditor;
