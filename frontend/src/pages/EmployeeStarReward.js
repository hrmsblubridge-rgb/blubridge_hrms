import { useCallback, useEffect, useRef, useState } from 'react';
import { Navigate } from 'react-router-dom';
import axios from 'axios';
import { toast } from 'sonner';
import { useAuth } from '../contexts/AuthContext';
import { MonthlyView } from '../components/brsf/employee/MonthlyView';
import { MonthComparison } from '../components/brsf/employee/MonthComparison';
import { RewardLevelsTab } from '../components/brsf/employee/RewardLevelsTab';

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

/**
 * Employee-facing Star Rewards — Monthly view + Month comparison.
 * Every figure is served by the existing V1/V2 engines through the read-only
 * employee endpoints; this page never calculates stars and never writes.
 */
const EmployeeStarReward = () => {
  const { token } = useAuth();
  const H = { Authorization: `Bearer ${token}` };

  const [allowed, setAllowed] = useState(null);     // module visibility — fail closed
  const [tab, setTab] = useState('monthly');
  const [months, setMonths] = useState([]);
  const [month, setMonth] = useState('');
  const [monthly, setMonthly] = useState(null);
  const [monthlyLoading, setMonthlyLoading] = useState(true);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [comparison, setComparison] = useState(null);
  const [comparisonError, setComparisonError] = useState('');
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonAvailable, setComparisonAvailable] = useState(true);
  const [levelsMonth, setLevelsMonth] = useState('');
  const [levels, setLevels] = useState(null);
  const [levelsLoading, setLevelsLoading] = useState(false);
  const monthRequest = useRef(0);
  const levelsRequest = useRef(0);

  useEffect(() => {
    let active = true;
    axios.get(`${API}/employee/module-visibility?t=${Date.now()}`, { headers: H })
      .then((res) => { if (active) setAllowed((res.data?.visible_modules || []).includes('star_reward')); })
      .catch(() => { if (active) setAllowed(false); });
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  useEffect(() => {
    if (allowed !== true) return;
    let active = true;
    (async () => {
      try {
        const res = await axios.get(`${API}/employee/star-rewards/months`, { headers: H });
        if (!active) return;
        setMonths(res.data?.months || []);
        setMonth(res.data?.default_month || '');
        setLevelsMonth(res.data?.default_month || '');
        setComparisonAvailable(!!res.data?.comparison_available);
        if (res.data?.comparison_default) {
          setFrom(res.data.comparison_default.from_month);
          setTo(res.data.comparison_default.to_month);
        }
        if (!res.data?.default_month) setMonthlyLoading(false);
      } catch (err) {
        if (active) {
          setMonthlyLoading(false);
          toast.error(err?.response?.data?.detail || 'Failed to load your reward months');
        }
      }
    })();
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [allowed, token]);

  useEffect(() => {
    if (!month || allowed !== true) return;
    const seq = ++monthRequest.current;
    setMonthlyLoading(true);
    axios.get(`${API}/employee/star-rewards/monthly`, { headers: H, params: { month } })
      .then((res) => {
        if (seq !== monthRequest.current) return;      // a newer month was selected
        setMonthly(res.data);
      })
      .catch((err) => {
        if (seq !== monthRequest.current) return;
        setMonthly(null);
        toast.error(err?.response?.data?.detail || 'Failed to load this reward month');
      })
      .finally(() => { if (seq === monthRequest.current) setMonthlyLoading(false); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [month, allowed, token]);

  useEffect(() => {
    if (!levelsMonth || allowed !== true || tab !== 'levels') return;
    const seq = ++levelsRequest.current;
    setLevelsLoading(true);
    axios.get(`${API}/employee/star-rewards/reward-levels`, { headers: H, params: { month: levelsMonth } })
      .then((res) => { if (seq === levelsRequest.current) setLevels(res.data); })
      .catch(() => { if (seq === levelsRequest.current) setLevels(null); })
      .finally(() => { if (seq === levelsRequest.current) setLevelsLoading(false); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [levelsMonth, allowed, tab, token]);

  const runComparison = useCallback(async (f, t) => {
    const fromM = f || from;
    const toM = t || to;
    setComparisonError('');
    if (!fromM || !toM) {
      setComparison(null);
      setComparisonError('Please select both the start and end months.');
      return;
    }
    if (fromM === toM) {
      setComparison(null);
      setComparisonError('Please select an end month later than the start month.');
      return;
    }
    if (fromM > toM) {
      setComparison(null);
      setComparisonError('The end month must be later than the start month.');
      return;
    }
    setComparisonLoading(true);
    try {
      const res = await axios.get(`${API}/employee/star-rewards/comparison`, {
        headers: H, params: { from_month: fromM, to_month: toM },
      });
      setComparison(res.data);
    } catch (err) {
      setComparison(null);
      setComparisonError(err?.response?.data?.detail || 'Failed to compare these months');
    } finally {
      setComparisonLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from, to, token]);

  useEffect(() => {
    if (tab === 'comparison' && !comparison && from && to && comparisonAvailable) runComparison(from, to);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, from, to, comparisonAvailable]);

  if (allowed === false) return <Navigate to="/employee/dashboard" replace />;
  if (allowed === null) {
    return <div className="p-6 text-sm text-slate-500" data-testid="rewards-loading">Loading your rewards…</div>;
  }

  const TabButton = ({ id, label }) => (
    <button type="button" onClick={() => setTab(id)} data-testid={`tab-${id}`}
            className={`relative px-1 pb-3 text-base font-semibold transition-colors ${
              tab === id ? 'text-[#0b5cba]' : 'text-slate-500 hover:text-slate-700'}`}>
      {label}
      <span className={`absolute inset-x-0 -bottom-px h-0.5 rounded-full transition-colors ${
        tab === id ? 'bg-[#0b5cba]' : 'bg-transparent'}`} />
    </button>
  );

  return (
    <div className="p-4 sm:p-6 lg:p-8" data-testid="employee-star-reward-page">
      <h1 className="text-2xl font-bold text-slate-900 sm:text-3xl">My Star Rewards</h1>
      <div className="mt-5 flex items-center gap-8 border-b border-slate-200">
        <TabButton id="monthly" label="Monthly view" />
        <TabButton id="comparison" label="Month comparison" />
        <TabButton id="levels" label="Reward Levels" />
      </div>

      <div className="mt-8">
        {tab === 'levels' ? (
          <RewardLevelsTab reference={levels} months={months} month={levelsMonth}
                           onMonthChange={setLevelsMonth} loading={levelsLoading} />
        ) : tab === 'monthly' ? (
          <MonthlyView data={monthly} months={months} month={month}
                       onMonthChange={setMonth} loading={monthlyLoading} />
        ) : (
          <MonthComparison months={months} from={from} to={to}
                           onFrom={setFrom} onTo={setTo}
                           onCompare={() => runComparison()}
                           data={comparison} error={comparisonError}
                           loading={comparisonLoading} available={comparisonAvailable}
                           onViewMonth={(m) => { setMonth(m); setTab('monthly'); }} />
        )}
      </div>
    </div>
  );
};

export default EmployeeStarReward;
