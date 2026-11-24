import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import { History, ChevronDown, Loader2, Send, Save, Trash2, Ban, RotateCcw, Eye, PencilLine } from 'lucide-react';
import { SectionEditor, sectionsProblem } from './SectionEditor';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { Textarea } from '../ui/textarea';
import { formatDate } from '../../lib/dateFormat';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;
const errMsg = (e, fb) => (typeof e?.response?.data?.detail === 'string' ? e.response.data.detail : fb);

const clone = (v) => JSON.parse(JSON.stringify(v ?? []));
// Drop blank bullets/rows so empty inputs never reach a published version.
const cleanSections = (sections) => sections.map((sec) => {
  const out = { ...sec, title: (sec.title || '').trim() };
  if (Array.isArray(out.items)) {
    out.items = out.items.filter((it) => (typeof it === 'string' ? it.trim() : Object.values(it).some((v) => String(v ?? '').trim())));
  }
  return out;
});

const STATUS_STYLE = {
  published: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  draft: 'bg-sky-50 text-sky-700 border-sky-200',
  superseded: 'bg-slate-100 text-slate-600 border-slate-200',
  discarded: 'bg-slate-50 text-slate-400 border-slate-200',
};

const HistoryList = ({ data }) => (
  <ul className="space-y-1.5" data-testid="policy-version-history">
    {data.versions.map((v) => (
      <li key={v.id} className="flex flex-wrap items-center gap-2 text-[12.5px]" data-testid={`policy-version-row-${v.id}`}>
        <span className="font-semibold text-slate-800">v{v.version}</span>
        <span className={`px-2 py-0.5 rounded-full border text-[11px] ${STATUS_STYLE[v.status] || STATUS_STYLE.superseded}`}>{v.status}</span>
        {v.published_at && <span className="text-slate-500">Published {formatDate(v.published_at)}</span>}
        <span className="text-slate-500">· {v.ack_count} acknowledgement(s)</span>
        {v.change_summary && <span className="text-slate-400 italic truncate max-w-[280px]">{v.change_summary}</span>}
      </li>
    ))}
    {data.legacy_ack_count > 0 && (
      <li className="text-[12px] text-slate-500">Legacy acknowledgements without a version reference: {data.legacy_ack_count} (kept for history)</li>
    )}
  </ul>
);

const useDraftForm = (policy, draft) => {
  const [form, setForm] = useState(null);
  useEffect(() => {
    const src = draft || { version: '', change_summary: '', effective_date: policy.effective_date, content: policy.content };
    setForm({
      version: src.version || '',
      change_summary: src.change_summary || '',
      effective_date: src.effective_date || '',
      overview: src.content?.overview || '',
      sections: clone(src.content?.sections),
    });
  }, [policy, draft]);
  return [form, setForm];
};

export const PolicyVersionPanel = ({ policy, canEdit, onPublished, SectionPreview }) => {
  const [preview, setPreview] = useState(false);
  const [open, setOpen] = useState(false);
  const [data, setData] = useState(null);
  const [busy, setBusy] = useState('');
  const [confirmPublish, setConfirmPublish] = useState(false);
  const [reason, setReason] = useState('');
  const draft = data?.versions?.find((v) => v.status === 'draft') || null;
  const [form, setForm] = useDraftForm(policy, draft);

  const load = useCallback(async () => {
    try {
      const { data: d } = await axios.get(`${API}/policies/${policy.id}/versions`);
      setData(d);
    } catch (e) { toast.error(errMsg(e, 'Could not load versions')); }
  }, [policy.id]);

  useEffect(() => { if (open) load(); }, [open, load]);

  const run = async (key, fn, ok) => {
    setBusy(key);
    try { await fn(); if (ok) toast.success(ok); await load(); } catch (e) { toast.error(errMsg(e, 'Action failed')); }
    setBusy('');
  };

  const sectionError = form ? sectionsProblem(form.sections) : '';
  const unsaved = !!(draft && form && (form.version !== draft.version || form.overview !== (draft.content?.overview || '')
    || JSON.stringify(form.sections) !== JSON.stringify(draft.content?.sections || [])
    || (form.change_summary || '') !== (draft.change_summary || '') || (form.effective_date || '') !== (draft.effective_date || '')));
  const saveDraft = () => run('save', async () => {
    await axios.put(`${API}/policies/${policy.id}/draft`, {
      version: form.version, change_summary: form.change_summary, effective_date: form.effective_date,
      // Keep every other existing content key untouched; only overview/sections are edited here.
      content: { ...(draft?.content || policy.content || {}), overview: form.overview, sections: cleanSections(form.sections) },
    });
  }, 'Draft saved (no acknowledgement is triggered)');

  const publish = () => run('publish', async () => {
    await axios.post(`${API}/policies/${policy.id}/publish`, { expected_current_version_id: data?.current_version_id });
    setConfirmPublish(false);
    onPublished?.();
  }, 'New version published — affected employees must acknowledge it');

  const discard = () => run('discard', () => axios.delete(`${API}/policies/${policy.id}/draft`), 'Draft discarded');
  const toggleWithdraw = () => run('withdraw', async () => {
    await axios.post(`${API}/policies/${policy.id}/withdraw`, data?.withdrawn ? { restore: true } : { reason });
    setReason('');
    onPublished?.();
  }, data?.withdrawn ? 'Policy restored' : 'Policy withdrawn');

  // Any edit or error while the confirm bar is open cancels the pending confirmation.
  useEffect(() => { if (unsaved || sectionError) setConfirmPublish(false); }, [unsaved, sectionError]);

  const f = (k) => (e) => setForm((prev) => ({ ...prev, [k]: e.target.value }));

  return (
    <div className="bg-white rounded-xl border border-slate-200 shadow-[0_1px_2px_rgba(0,0,0,0.04)]" data-testid={`policy-versions-${policy.id}`}>
      <button type="button" onClick={() => setOpen((o) => !o)} className="w-full flex items-center gap-2 px-4 py-3 text-[13px] font-semibold text-slate-700" data-testid={`policy-versions-toggle-${policy.id}`}>
        <History className="w-4 h-4 text-slate-400" /> Versions &amp; Publishing
        <span className="text-[11px] font-normal text-slate-500">· current v{policy.version}{policy.version_published_at ? ` · published ${formatDate(policy.version_published_at)}` : ''}</span>
        {policy.withdrawn && <span className="text-[11px] font-medium text-red-600 bg-red-50 border border-red-200 rounded-full px-2 py-0.5">Withdrawn</span>}
        <ChevronDown className={`w-4 h-4 ml-auto text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div className="px-4 pb-4 space-y-4 border-t border-slate-100 pt-3">
          {!data ? <Loader2 className="w-4 h-4 animate-spin text-slate-400" /> : <HistoryList data={data} />}
          {canEdit && data && form && (
            <div className="space-y-2.5 rounded-lg bg-slate-50 border border-slate-200 p-3" data-testid={`policy-draft-editor-${policy.id}`}>
              <p className="text-[12px] font-semibold text-slate-700">{draft ? `Draft v${draft.version} (unpublished)` : 'New draft version'}</p>
              <div className="grid sm:grid-cols-3 gap-2">
                <Input placeholder="New version label e.g. 2.4" value={form.version} onChange={f('version')} data-testid={`draft-version-${policy.id}`} />
                <Input type="date" value={form.effective_date || ''} onChange={f('effective_date')} data-testid={`draft-effective-${policy.id}`} />
                <Input placeholder="Change summary" value={form.change_summary} onChange={f('change_summary')} data-testid={`draft-summary-${policy.id}`} />
              </div>
              <Textarea rows={3} placeholder="Overview" value={form.overview} onChange={f('overview')} data-testid={`draft-overview-${policy.id}`} />
              <div className="flex items-center gap-1 rounded-full bg-white border border-slate-200 p-0.5 w-fit">
                <button type="button" onClick={() => setPreview(false)} className={`px-3 py-1 rounded-full text-[12px] flex items-center gap-1 ${!preview ? 'bg-[#063c88] text-white' : 'text-slate-600'}`} data-testid={`draft-mode-edit-${policy.id}`}><PencilLine className="w-3.5 h-3.5" /> Edit sections</button>
                <button type="button" onClick={() => setPreview(true)} className={`px-3 py-1 rounded-full text-[12px] flex items-center gap-1 ${preview ? 'bg-[#063c88] text-white' : 'text-slate-600'}`} data-testid={`draft-mode-preview-${policy.id}`}><Eye className="w-3.5 h-3.5" /> Preview</button>
              </div>
              {preview ? (
                <div className="space-y-3 rounded-lg bg-white border border-slate-200 p-3" data-testid={`draft-preview-${policy.id}`}>
                  {form.overview && <p className="text-[14px] text-slate-700 whitespace-pre-line">{form.overview}</p>}
                  {cleanSections(form.sections).map((sec, i) => <SectionPreview key={i} section={sec} accent="#063c88" />)}
                </div>
              ) : (
                <SectionEditor sections={form.sections} onChange={(sections) => setForm((prev) => ({ ...prev, sections }))} policyId={policy.id} />
              )}
              {sectionError && <p className="text-[12px] text-red-600" data-testid={`draft-sections-error-${policy.id}`}>{sectionError}</p>}
              <div className="flex flex-wrap gap-2 justify-end">
                {draft && (
                  <Button size="sm" variant="outline" onClick={discard} disabled={!!busy} data-testid={`draft-discard-${policy.id}`}>
                    <Trash2 className="w-3.5 h-3.5 mr-1.5" /> Discard
                  </Button>
                )}
                <Button size="sm" variant="outline" onClick={saveDraft} disabled={!!busy || !form.version || !!sectionError} data-testid={`draft-save-${policy.id}`}>
                  {busy === 'save' ? <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" /> : <Save className="w-3.5 h-3.5 mr-1.5" />} Save Draft
                </Button>
                {draft && !confirmPublish && (
                  <Button size="sm" className="bg-[#063c88] hover:bg-[#052d66] text-white" onClick={() => setConfirmPublish(true)} disabled={!!busy || !!sectionError || unsaved} data-testid={`draft-publish-${policy.id}`}>
                    <Send className="w-3.5 h-3.5 mr-1.5" /> Publish v{draft.version}
                  </Button>
                )}
              </div>
              {draft && unsaved && <p className="text-[12px] text-amber-700 text-right" data-testid={`draft-unsaved-${policy.id}`}>Save the draft before publishing — only the saved draft is published.</p>}
              {draft && confirmPublish && (
                <div className="flex flex-wrap items-center gap-2 justify-end text-[12.5px] text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-3 py-2" data-testid={`draft-publish-confirm-${policy.id}`}>
                  Publishing v{draft.version} requires every applicable employee to acknowledge it before using other modules.
                  <Button size="sm" variant="outline" onClick={() => setConfirmPublish(false)} data-testid={`draft-publish-cancel-${policy.id}`}>Cancel</Button>
                  <Button size="sm" className="bg-[#063c88] hover:bg-[#052d66] text-white" onClick={publish} disabled={!!busy || unsaved || !!sectionError} data-testid={`draft-publish-confirm-btn-${policy.id}`}>
                    {busy === 'publish' ? <Loader2 className="w-3.5 h-3.5 mr-1.5 animate-spin" /> : null} Confirm publish
                  </Button>
                </div>
              )}
            </div>
          )}
          {canEdit && data && (
            <div className="flex flex-wrap items-center gap-2 justify-end">
              {!data.withdrawn && (
                <Input className="max-w-xs h-8" placeholder="Reason for withdrawal" value={reason} onChange={(e) => setReason(e.target.value)} data-testid={`policy-withdraw-reason-${policy.id}`} />
              )}
              <Button size="sm" variant="outline" onClick={toggleWithdraw} disabled={!!busy || (!data.withdrawn && !reason.trim())} data-testid={`policy-withdraw-${policy.id}`}>
                {data.withdrawn ? <><RotateCcw className="w-3.5 h-3.5 mr-1.5" /> Restore policy</> : <><Ban className="w-3.5 h-3.5 mr-1.5" /> Withdraw policy</>}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default PolicyVersionPanel;
