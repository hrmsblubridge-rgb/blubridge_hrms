import { useState, useEffect, useMemo } from 'react';
import axios from 'axios';
import { toast } from 'sonner';
import {
  KeyRound, Plus, Copy, Download, RotateCw, Ban, CheckCircle2, ShieldOff,
  Trash2, Loader2, History, FileJson, Edit2, Eye,
} from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { Label } from './ui/label';
import { Textarea } from './ui/textarea';
import { Badge } from './ui/badge';
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from './ui/table';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from './ui/select';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from './ui/dialog';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const OPERATIONS = [
  { value: 'employee.create', label: 'Create Employee Only' },
  { value: 'employee.deactivate', label: 'Deactivate Employee Only' },
];

const statusTone = {
  Active: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  Disabled: 'bg-amber-50 text-amber-700 border-amber-200',
  Expired: 'bg-slate-100 text-slate-600 border-slate-200',
  Revoked: 'bg-red-50 text-red-700 border-red-200',
};

const copy = async (text, what) => {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      throw new Error('clipboard unavailable');
    }
    toast.success(`${what} copied`);
  } catch {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
      toast.success(`${what} copied`);
    } catch {
      toast.error('Copy failed — select and copy manually');
    }
  }
};

const Card = ({ title, subtitle, action, children }) => (
  <div className="bg-white rounded-2xl border border-slate-200/80 overflow-hidden">
    <div className="flex items-center justify-between p-5 border-b border-slate-100">
      <div>
        <h3 className="text-lg font-semibold text-slate-900" style={{ fontFamily: 'Outfit' }}>{title}</h3>
        {subtitle && <p className="text-xs text-slate-500 mt-0.5">{subtitle}</p>}
      </div>
      {action}
    </div>
    {children}
  </div>
);

const Row = ({ label, value, testId, mono }) => (
  <div className="flex items-start gap-3 py-1.5">
    <span className="text-xs text-slate-500 w-44 shrink-0 pt-0.5">{label}</span>
    <span className={`text-sm text-slate-800 break-all ${mono ? 'font-mono' : ''}`} data-testid={testId}>{value}</span>
  </div>
);

const DocBlock = ({ docs }) => {
  if (!docs) return null;
  const reqJson = JSON.stringify(docs.request_example, null, 2);
  return (
    <div className="space-y-4" data-testid="api-docs-block">
      <div className="rounded-xl border border-slate-200 p-4 bg-slate-50/60">
        <Row label="Operation" value={`${docs.operation_label} (${docs.operation})`} testId="doc-operation" />
        <Row label="Method" value={docs.method} testId="doc-method" />
        <Row label="API URL" value={docs.api_url} testId="doc-api-url" mono />
        <Row label="Authorization" value="Bearer &lt;API_KEY&gt;" testId="doc-auth-header" mono />
        <Row label="Content-Type" value={docs.content_type} testId="doc-content-type" mono />
        <div className="flex gap-2 mt-3">
          <Button size="sm" variant="outline" onClick={() => copy(docs.api_url, 'API URL')} data-testid="copy-api-url-btn">
            <Copy className="w-3.5 h-3.5 mr-1" /> Copy API URL
          </Button>
          <Button size="sm" variant="outline" onClick={() => copy(reqJson, 'Request JSON')} data-testid="copy-json-btn">
            <Copy className="w-3.5 h-3.5 mr-1" /> Copy JSON
          </Button>
        </div>
      </div>

      <div>
        <h4 className="text-sm font-semibold text-slate-800 mb-2">Required Fields</h4>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Field</TableHead><TableHead>Type</TableHead><TableHead>Description</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {(docs.required_fields || []).map((f) => (
              <TableRow key={f.field}>
                <TableCell className="font-mono text-xs">{f.field}</TableCell>
                <TableCell className="text-xs text-slate-600">{f.type}</TableCell>
                <TableCell className="text-xs text-slate-600">{f.description}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>

      {(docs.optional_fields || []).length > 0 && (
        <div>
          <h4 className="text-sm font-semibold text-slate-800 mb-2">Optional Fields</h4>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Field</TableHead><TableHead>Type</TableHead><TableHead>Description</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {docs.optional_fields.map((f) => (
                <TableRow key={f.field}>
                  <TableCell className="font-mono text-xs">{f.field}</TableCell>
                  <TableCell className="text-xs text-slate-600">{f.type}</TableCell>
                  <TableCell className="text-xs text-slate-600">{f.description}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}

      <div>
        <h4 className="text-sm font-semibold text-slate-800 mb-2">JSON Request Example</h4>
        <pre className="text-xs bg-slate-900 text-slate-100 rounded-xl p-4 overflow-auto whitespace-pre-wrap break-all" data-testid="doc-request-json">{reqJson}</pre>
      </div>

      {docs.additional_actions?.reissue_credentials && (
        <div>
          <h4 className="text-sm font-semibold text-slate-800 mb-2">Credential Reissue (existing active employee)</h4>
          <p className="text-xs text-slate-600 mb-2">{docs.additional_actions.reissue_credentials.description}</p>
          <pre className="text-xs bg-slate-900 text-slate-100 rounded-xl p-4 overflow-auto whitespace-pre-wrap break-all" data-testid="doc-reissue-json">
            {JSON.stringify(docs.additional_actions.reissue_credentials.request_example, null, 2)}
          </pre>
        </div>
      )}

      <div className="grid md:grid-cols-2 gap-4">
        <div>
          <h4 className="text-sm font-semibold text-slate-800 mb-2">Success Response</h4>
          <pre className="text-xs bg-slate-50 border border-slate-200 rounded-xl p-4 overflow-auto whitespace-pre-wrap break-all" data-testid="doc-success-json">
            {JSON.stringify(docs.success_response_example, null, 2)}
          </pre>
        </div>
        <div>
          <h4 className="text-sm font-semibold text-slate-800 mb-2">Validation Error (422)</h4>
          <pre className="text-xs bg-slate-50 border border-slate-200 rounded-xl p-4 overflow-auto whitespace-pre-wrap break-all" data-testid="doc-validation-json">
            {JSON.stringify(docs.validation_error_example, null, 2)}
          </pre>
        </div>
        <div>
          <h4 className="text-sm font-semibold text-slate-800 mb-2">Authentication Error (401)</h4>
          <pre className="text-xs bg-slate-50 border border-slate-200 rounded-xl p-4 overflow-auto whitespace-pre-wrap break-all">
            {JSON.stringify(docs.authentication_error_example, null, 2)}
          </pre>
        </div>
        <div>
          <h4 className="text-sm font-semibold text-slate-800 mb-2">Permission Error (403)</h4>
          <pre className="text-xs bg-slate-50 border border-slate-200 rounded-xl p-4 overflow-auto whitespace-pre-wrap break-all">
            {JSON.stringify(docs.permission_error_example, null, 2)}
          </pre>
        </div>
      </div>

      <div>
        <h4 className="text-sm font-semibold text-slate-800 mb-2">Duplicate / Idempotency Behaviour</h4>
        <ul className="text-xs text-slate-600 list-disc pl-5 space-y-1">
          {Object.entries(docs.idempotency || {}).map(([k, v]) => (
            <li key={k}><span className="font-mono">{k}</span>: {v}</li>
          ))}
        </ul>
      </div>

      <div>
        <h4 className="text-sm font-semibold text-slate-800 mb-2">HTTP Status Codes</h4>
        <ul className="text-xs text-slate-600 list-disc pl-5 space-y-1">
          {Object.entries(docs.status_codes || {}).map(([k, v]) => (
            <li key={k}><span className="font-mono">{k}</span> — {v}</li>
          ))}
        </ul>
      </div>
    </div>
  );
};

export const ApiKeyManagementTab = ({ authHeaders }) => {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [form, setForm] = useState({ name: '', description: '', operation: '', expires_in_days: '' });
  const [created, setCreated] = useState(null);     // { key, api_key, documentation }
  const [detail, setDetail] = useState(null);       // { key, documentation }
  const [editRow, setEditRow] = useState(null);
  const [editForm, setEditForm] = useState({ name: '', description: '' });
  const [usage, setUsage] = useState(null);
  const [confirmAction, setConfirmAction] = useState(null); // { row, action }

  const fetchRows = async () => {
    try {
      setLoading(true);
      const r = await axios.get(`${API}/settings/api-keys`, { headers: authHeaders });
      setRows(r.data?.keys || []);
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Failed to load API keys');
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { fetchRows(); }, []); // eslint-disable-line

  const submitCreate = async () => {
    if (!form.name.trim()) return toast.error('API Key Name is required');
    if (!form.operation) return toast.error('Allowed Operation is required');
    setBusy(true);
    try {
      const payload = {
        name: form.name.trim(),
        description: form.description.trim(),
        operation: form.operation,
        expires_in_days: form.expires_in_days ? Number(form.expires_in_days) : null,
      };
      const r = await axios.post(`${API}/settings/api-keys`, payload, { headers: authHeaders });
      setCreateOpen(false);
      setCreated(r.data);
      setForm({ name: '', description: '', operation: '', expires_in_days: '' });
      await fetchRows();
      toast.success('API key created — copy the secret now, it is shown only once');
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Could not create API key');
    } finally { setBusy(false); }
  };

  const openDetail = async (row) => {
    try {
      const r = await axios.get(`${API}/settings/api-keys/${row.id}`, { headers: authHeaders });
      setDetail(r.data);
    } catch {
      toast.error('Could not load API key details');
    }
  };

  const openUsage = async (row) => {
    try {
      const r = await axios.get(`${API}/settings/api-keys/${row.id}/usage`, { headers: authHeaders });
      setUsage({ row, rows: r.data?.usage || [] });
    } catch {
      toast.error('Could not load usage history');
    }
  };

  const saveEdit = async () => {
    setBusy(true);
    try {
      await axios.put(`${API}/settings/api-keys/${editRow.id}`,
        { name: editForm.name, description: editForm.description }, { headers: authHeaders });
      toast.success('API key updated');
      setEditRow(null);
      await fetchRows();
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Update failed');
    } finally { setBusy(false); }
  };

  const runAction = async () => {
    const { row, action } = confirmAction;
    setBusy(true);
    try {
      let r;
      if (action === 'archive') {
        r = await axios.delete(`${API}/settings/api-keys/${row.id}`, { headers: authHeaders });
      } else {
        r = await axios.post(`${API}/settings/api-keys/${row.id}/${action}`, {}, { headers: authHeaders });
      }
      setConfirmAction(null);
      await fetchRows();
      if (action === 'rotate' && r.data?.api_key) {
        const docsRes = await axios.get(`${API}/settings/api-keys/${row.id}`, { headers: authHeaders });
        setCreated({ key: r.data.key, api_key: r.data.api_key, documentation: docsRes.data?.documentation });
        toast.success('API key rotated — copy the new secret now');
      } else {
        toast.success(`API key ${action}d`);
      }
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Action failed');
    } finally { setBusy(false); }
  };

  const downloadDocs = async (row) => {
    try {
      const r = await axios.get(`${API}/settings/api-keys/${row.id}/documentation?download=true`,
        { headers: authHeaders, responseType: 'blob' });
      const url = window.URL.createObjectURL(new Blob([r.data], { type: 'application/json' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = `hrms-${row.operation.replace('.', '-')}-api.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
      toast.success('API documentation downloaded');
    } catch {
      toast.error('Download failed');
    }
  };

  const opLabel = (op) => OPERATIONS.find((o) => o.value === op)?.label || op;

  return (
    <>
      <Card
        title="API Key Management"
        subtitle="Operation-scoped keys for the Google Sheets employee automation"
        action={
          <Button onClick={() => setCreateOpen(true)} data-testid="create-api-key-btn" className="bg-[#063c88] hover:bg-[#04274f]">
            <Plus className="w-4 h-4 mr-1" /> Create API Key
          </Button>
        }
      >
        <Table data-testid="api-keys-table">
          <TableHeader>
            <TableRow>
              <TableHead>Name</TableHead>
              <TableHead>Allowed Operation</TableHead>
              <TableHead>Key</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Last Used</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading && (
              <TableRow><TableCell colSpan={6} className="text-center py-6"><Loader2 className="w-4 h-4 animate-spin inline" /></TableCell></TableRow>
            )}
            {!loading && rows.length === 0 && (
              <TableRow><TableCell colSpan={6} className="text-center text-sm text-slate-500 py-8">No API keys yet</TableCell></TableRow>
            )}
            {!loading && rows.map((r) => (
              <TableRow key={r.id} data-testid={`api-key-row-${r.key_id}`}>
                <TableCell>
                  <div className="font-medium text-slate-900">{r.name}</div>
                  {r.description && <div className="text-xs text-slate-500">{r.description}</div>}
                </TableCell>
                <TableCell><Badge variant="outline" className="font-mono text-[11px]">{opLabel(r.operation)}</Badge></TableCell>
                <TableCell className="font-mono text-xs text-slate-600">{r.masked_key}</TableCell>
                <TableCell>
                  <Badge className={`border ${statusTone[r.status] || ''}`} data-testid={`api-key-status-${r.key_id}`}>{r.status}</Badge>
                </TableCell>
                <TableCell className="text-xs text-slate-600">{r.last_used_at ? new Date(r.last_used_at).toLocaleString() : '—'}</TableCell>
                <TableCell className="text-right whitespace-nowrap">
                  <Button variant="ghost" size="sm" title="View details & documentation" onClick={() => openDetail(r)} data-testid={`view-api-key-${r.key_id}`}>
                    <Eye className="w-4 h-4" />
                  </Button>
                  <Button variant="ghost" size="sm" title="Usage history" onClick={() => openUsage(r)} data-testid={`usage-api-key-${r.key_id}`}>
                    <History className="w-4 h-4" />
                  </Button>
                  <Button variant="ghost" size="sm" title="Download documentation" onClick={() => downloadDocs(r)} data-testid={`download-docs-${r.key_id}`}>
                    <Download className="w-4 h-4" />
                  </Button>
                  <Button variant="ghost" size="sm" title="Edit name / description"
                    onClick={() => { setEditRow(r); setEditForm({ name: r.name, description: r.description || '' }); }}
                    data-testid={`edit-api-key-${r.key_id}`}>
                    <Edit2 className="w-4 h-4" />
                  </Button>
                  {r.status === 'Active' && (
                    <Button variant="ghost" size="sm" title="Disable" onClick={() => setConfirmAction({ row: r, action: 'disable' })} data-testid={`disable-api-key-${r.key_id}`}>
                      <Ban className="w-4 h-4" />
                    </Button>
                  )}
                  {r.status === 'Disabled' && (
                    <Button variant="ghost" size="sm" title="Reactivate" className="text-emerald-700" onClick={() => setConfirmAction({ row: r, action: 'reactivate' })} data-testid={`reactivate-api-key-${r.key_id}`}>
                      <CheckCircle2 className="w-4 h-4" />
                    </Button>
                  )}
                  {r.status !== 'Revoked' && (
                    <>
                      <Button variant="ghost" size="sm" title="Rotate secret" onClick={() => setConfirmAction({ row: r, action: 'rotate' })} data-testid={`rotate-api-key-${r.key_id}`}>
                        <RotateCw className="w-4 h-4" />
                      </Button>
                      <Button variant="ghost" size="sm" title="Revoke permanently" className="text-red-600" onClick={() => setConfirmAction({ row: r, action: 'revoke' })} data-testid={`revoke-api-key-${r.key_id}`}>
                        <ShieldOff className="w-4 h-4" />
                      </Button>
                    </>
                  )}
                  <Button variant="ghost" size="sm" title="Archive" className="text-red-600" onClick={() => setConfirmAction({ row: r, action: 'archive' })} data-testid={`archive-api-key-${r.key_id}`}>
                    <Trash2 className="w-4 h-4" />
                  </Button>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>

      {/* Create */}
      <Dialog open={createOpen} onOpenChange={(o) => !o && setCreateOpen(false)}>
        <DialogContent data-testid="create-api-key-dialog">
          <DialogHeader>
            <DialogTitle>Create API Key</DialogTitle>
            <DialogDescription>The operation is permanent — a key can never be converted to another operation.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div>
              <Label>API Key Name *</Label>
              <Input value={form.name} placeholder="Google Sheet Employee Creation"
                onChange={(e) => setForm({ ...form, name: e.target.value })} data-testid="api-key-name-input" />
            </div>
            <div>
              <Label>Description</Label>
              <Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} data-testid="api-key-desc-input" />
            </div>
            <div>
              <Label>Allowed Operation *</Label>
              <Select value={form.operation} onValueChange={(v) => setForm({ ...form, operation: v })}>
                <SelectTrigger data-testid="api-key-operation-select"><SelectValue placeholder="Select operation" /></SelectTrigger>
                <SelectContent>
                  {OPERATIONS.map((o) => (
                    <SelectItem key={o.value} value={o.value} data-testid={`api-key-op-${o.value}`}>{o.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label>Expiration (days, optional)</Label>
              <Input type="number" min="1" value={form.expires_in_days}
                onChange={(e) => setForm({ ...form, expires_in_days: e.target.value })} data-testid="api-key-expiry-input" />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setCreateOpen(false)}>Cancel</Button>
            <Button onClick={submitCreate} disabled={busy} className="bg-[#063c88] hover:bg-[#04274f]" data-testid="api-key-submit-btn">
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Generate Key'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Created / rotated secret + documentation */}
      <Dialog open={!!created} onOpenChange={(o) => !o && setCreated(null)}>
        <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto" data-testid="api-key-created-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><KeyRound className="w-5 h-5 text-[#063c88]" /> API Key Ready</DialogTitle>
            <DialogDescription>Copy the key now — the full secret is shown only once and cannot be retrieved later.</DialogDescription>
          </DialogHeader>
          {created && (
            <div className="space-y-4">
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-4">
                <Row label="API Key Name" value={created.key?.name} testId="created-key-name" />
                <Row label="Allowed Operation" value={opLabel(created.key?.operation)} testId="created-key-operation" />
                <div className="flex items-start gap-3 py-1.5">
                  <span className="text-xs text-slate-500 w-44 shrink-0 pt-0.5">Generated API Key</span>
                  <span className="text-sm font-mono break-all text-slate-900" data-testid="created-api-key-value">{created.api_key}</span>
                </div>
                <Button size="sm" className="mt-2 bg-[#063c88] hover:bg-[#04274f]" onClick={() => copy(created.api_key, 'API key')} data-testid="copy-api-key-btn">
                  <Copy className="w-3.5 h-3.5 mr-1" /> Copy API Key
                </Button>
              </div>
              <DocBlock docs={created.documentation} />
              <Button variant="outline" onClick={() => downloadDocs(created.key)} data-testid="created-download-docs-btn">
                <Download className="w-4 h-4 mr-1" /> Download API Documentation
              </Button>
            </div>
          )}
          <DialogFooter>
            <Button onClick={() => setCreated(null)} data-testid="created-close-btn">Done</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Details + docs */}
      <Dialog open={!!detail} onOpenChange={(o) => !o && setDetail(null)}>
        <DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto" data-testid="api-key-detail-dialog">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><FileJson className="w-5 h-5 text-[#063c88]" /> {detail?.key?.name}</DialogTitle>
            <DialogDescription>API URL and documentation stay available after the secret is hidden.</DialogDescription>
          </DialogHeader>
          {detail && (
            <div className="space-y-4">
              <div className="rounded-xl border border-slate-200 p-4">
                <Row label="Status" value={detail.key.status} testId="detail-status" />
                <Row label="Key ID" value={detail.key.masked_key} mono />
                <Row label="Created" value={detail.key.created_at ? new Date(detail.key.created_at).toLocaleString() : '—'} />
                <Row label="Expires" value={detail.key.expires_at ? new Date(detail.key.expires_at).toLocaleString() : 'No expiry'} />
                <Row label="Requests" value={String(detail.key.usage_count || 0)} />
              </div>
              <DocBlock docs={detail.documentation} />
              <Button variant="outline" onClick={() => downloadDocs(detail.key)} data-testid="detail-download-docs-btn">
                <Download className="w-4 h-4 mr-1" /> Download API Documentation
              </Button>
            </div>
          )}
        </DialogContent>
      </Dialog>

      {/* Edit metadata */}
      <Dialog open={!!editRow} onOpenChange={(o) => !o && setEditRow(null)}>
        <DialogContent data-testid="api-key-edit-dialog">
          <DialogHeader>
            <DialogTitle>Edit API Key</DialogTitle>
            <DialogDescription>Only the name and description can change. The allowed operation is immutable.</DialogDescription>
          </DialogHeader>
          <div className="space-y-3 py-2">
            <div>
              <Label>API Key Name *</Label>
              <Input value={editForm.name} onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} data-testid="api-key-edit-name-input" />
            </div>
            <div>
              <Label>Description</Label>
              <Textarea value={editForm.description} onChange={(e) => setEditForm({ ...editForm, description: e.target.value })} data-testid="api-key-edit-desc-input" />
            </div>
            <div className="text-xs text-slate-500">
              Allowed Operation: <span className="font-mono">{editRow?.operation}</span> (cannot be changed)
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditRow(null)}>Cancel</Button>
            <Button onClick={saveEdit} disabled={busy} className="bg-[#063c88] hover:bg-[#04274f]" data-testid="api-key-edit-save-btn">Save</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Usage history */}
      <Dialog open={!!usage} onOpenChange={(o) => !o && setUsage(null)}>
        <DialogContent className="max-w-5xl max-h-[85vh] overflow-y-auto" data-testid="api-key-usage-dialog">
          <DialogHeader>
            <DialogTitle>API Usage History — {usage?.row?.name}</DialogTitle>
            <DialogDescription>Secrets and passwords are never stored in this history.</DialogDescription>
          </DialogHeader>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Date/Time</TableHead>
                <TableHead>Key</TableHead>
                <TableHead>Allowed</TableHead>
                <TableHead>Requested</TableHead>
                <TableHead>Employee</TableHead>
                <TableHead>Request ID</TableHead>
                <TableHead>Result</TableHead>
                <TableHead>HTTP</TableHead>
                <TableHead>Failure Reason</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(usage?.rows || []).length === 0 && (
                <TableRow><TableCell colSpan={9} className="text-center text-sm text-slate-500 py-8">No API calls recorded yet</TableCell></TableRow>
              )}
              {(usage?.rows || []).map((u) => (
                <TableRow key={u.id} data-testid={`usage-row-${u.id}`}>
                  <TableCell className="text-xs">{new Date(u.created_at).toLocaleString()}</TableCell>
                  <TableCell className="text-xs font-mono">{u.key_id}</TableCell>
                  <TableCell className="text-xs">{u.allowed_operation}</TableCell>
                  <TableCell className="text-xs">{u.requested_operation}</TableCell>
                  <TableCell className="text-xs">{u.target_employee_id || '—'}</TableCell>
                  <TableCell className="text-xs font-mono">{u.request_id || '—'}</TableCell>
                  <TableCell className="text-xs">{u.result}</TableCell>
                  <TableCell className="text-xs">{u.http_status}</TableCell>
                  <TableCell className="text-xs text-slate-600">{u.failure_reason || '—'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </DialogContent>
      </Dialog>

      {/* Confirm lifecycle action */}
      <Dialog open={!!confirmAction} onOpenChange={(o) => !o && setConfirmAction(null)}>
        <DialogContent data-testid="api-key-confirm-dialog">
          <DialogHeader>
            <DialogTitle className="capitalize">{confirmAction?.action} API Key</DialogTitle>
            <DialogDescription>
              {confirmAction?.action === 'revoke' && 'This permanently invalidates the key. It can never be used again.'}
              {confirmAction?.action === 'rotate' && 'A new secret is generated and shown once. The old secret stops working immediately.'}
              {confirmAction?.action === 'disable' && 'API access is blocked immediately. You can reactivate it later.'}
              {confirmAction?.action === 'reactivate' && 'The key will accept requests again.'}
              {confirmAction?.action === 'archive' && 'The key is revoked and removed from this list. Security history is preserved.'}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirmAction(null)}>Cancel</Button>
            <Button onClick={runAction} disabled={busy} className="bg-[#063c88] hover:bg-[#04274f]" data-testid="api-key-confirm-btn">
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : 'Confirm'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
};

export default ApiKeyManagementTab;
