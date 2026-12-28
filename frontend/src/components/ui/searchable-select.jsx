import { useState, useEffect, useRef, useMemo } from 'react';
import { Search } from 'lucide-react';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from './select';
import { Input } from './input';

const SEARCH_MIN_CHARS = 3;
const DEBOUNCE_MS = 300;

const normalise = (o) => (typeof o === 'string' ? { value: o, label: o } : o);

/**
 * The existing Select with a search box inside it.
 * - searching starts at 3 trimmed characters; below that the normal option list shows
 * - ~300 ms debounce, restarted on every keystroke, previous timer cancelled
 * - an in-flight server search is aborted; out-of-order responses are discarded by
 *   request sequence, so only the latest query can update the list
 * - selection, keyboard navigation and the existing styling are untouched
 * - no free text: the list only ever offers existing options
 */
export const SearchableSelect = ({
  value, onValueChange, options = [], placeholder = 'Select', disabled = false,
  testid = 'searchable-select', triggerClassName = '', onSearch = null, emptyLabel = 'No matching results',
  searchPlaceholder = 'Type at least 3 characters',
}) => {
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState('');
  const [remote, setRemote] = useState(null);
  const [loading, setLoading] = useState(false);
  const timer = useRef(null);
  const seq = useRef(0);
  const abort = useRef(null);

  const all = useMemo(() => (options || []).map(normalise).filter((o) => o && o.value), [options]);

  // Reset every transient piece of search state when the field is closed or the
  // parent list changes (switching employee / reopening the form).
  useEffect(() => {
    if (!open) {
      setTerm('');
      setRemote(null);
      setLoading(false);
      if (timer.current) clearTimeout(timer.current);
      if (abort.current) abort.current.abort();
      seq.current += 1;
    }
  }, [open]);

  useEffect(() => {
    setTerm('');
    setRemote(null);
    if (timer.current) clearTimeout(timer.current);
    if (abort.current) abort.current.abort();
    seq.current += 1;
  }, [options]);

  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);           // cancel the scheduled search
    const q = term.trim();
    if (q.length < SEARCH_MIN_CHARS) {
      if (abort.current) abort.current.abort();               // drop anything in flight
      setRemote(null);
      setLoading(false);
      return;
    }
    if (!onSearch) {
      timer.current = setTimeout(() => {
        const mine = ++seq.current;
        const low = q.toLowerCase();
        const hits = all.filter((o) => String(o.label).toLowerCase().includes(low));
        if (mine === seq.current) setRemote(hits);            // only the latest query wins
      }, DEBOUNCE_MS);
      return () => clearTimeout(timer.current);
    }
    timer.current = setTimeout(async () => {
      const mine = ++seq.current;
      if (abort.current) abort.current.abort();
      const controller = new AbortController();
      abort.current = controller;
      setLoading(true);
      try {
        const hits = await onSearch(q, controller.signal);
        if (mine === seq.current) setRemote((hits || []).map(normalise));
      } catch {
        if (mine === seq.current) setRemote([]);
      } finally {
        if (mine === seq.current) setLoading(false);
      }
    }, DEBOUNCE_MS);
    return () => clearTimeout(timer.current);
  }, [term, all, onSearch]);

  const shown = remote === null ? all : remote;

  return (
    <Select value={value} onValueChange={onValueChange} disabled={disabled}
      open={open} onOpenChange={setOpen}>
      <SelectTrigger className={triggerClassName} data-testid={testid}>
        <SelectValue placeholder={placeholder} />
      </SelectTrigger>
      <SelectContent>
        <div className="p-2 sticky top-0 bg-white z-10 border-b border-slate-100">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <Input value={term} onChange={(e) => setTerm(e.target.value)}
              placeholder={searchPlaceholder} className="h-8 pl-8 text-xs rounded-lg"
              onKeyDown={(e) => e.stopPropagation()}
              data-testid={`${testid}-search`} autoComplete="off" />
          </div>
        </div>
        {loading && <div className="px-3 py-2 text-xs text-slate-400" data-testid={`${testid}-loading`}>Searching…</div>}
        {!loading && shown.length === 0 && (
          <div className="px-3 py-3 text-xs text-slate-400" data-testid={`${testid}-empty`}>{emptyLabel}</div>
        )}
        {!loading && shown.map((o) => (
          <SelectItem key={o.value} value={o.value} data-testid={`${testid}-option-${o.value}`}>
            {o.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
};

export default SearchableSelect;
