import { MonthSelect } from './EmployeeStarBits';
import { RewardLevelsTable, PolicyBadge } from '../RewardLevelsTable';

/** Employee policy reference — generic levels only, never a personal amount. */
export const RewardLevelsTab = ({ reference, months, month, onMonthChange, loading }) => (
  <div className="space-y-6" data-testid="reward-levels-view">
    <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-2xl font-bold text-slate-900 sm:text-3xl" data-testid="reward-levels-heading">
          Reward Levels
        </h2>
        {reference?.version && <PolicyBadge version={reference.version} />}
      </div>
      <div className="flex items-center gap-3">
        <span className="hidden text-sm text-slate-500 sm:inline">Reward month</span>
        <MonthSelect value={month} months={months} onChange={onMonthChange}
                     testId="reward-levels-month-select" />
      </div>
    </div>

    <div className="rounded-xl border border-slate-200 bg-white">
      <h3 className="px-5 pb-1 pt-5 text-lg font-bold text-slate-900 sm:px-6">
        Star ratings and payout bands
      </h3>
      {loading ? (
        <div className="px-5 py-10 sm:px-6" data-testid="reward-levels-loading">
          <div className="h-40 animate-pulse rounded-lg bg-slate-100" />
        </div>
      ) : (
        <div className="pt-3">
          <RewardLevelsTable reference={reference} testId="employee-reward-levels-table" />
        </div>
      )}
    </div>
  </div>
);
