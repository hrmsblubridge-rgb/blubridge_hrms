import { useEffect, useRef, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { toast } from 'sonner';
import { useAuth } from '../contexts/AuthContext';

export const EMPLOYEE_POLICY_PATH = '/employee/policies';
export const ADMIN_POLICY_PATH = '/policies';

const EMPLOYEE_ALLOWED = ['/employee/dashboard', '/employee/policies', '/employee/documents', '/employee/onboarding'];
const ADMIN_ALLOWED = ['/dashboard', '/policies', '/policies/acknowledgements', '/change-password'];

export const isPolicyAllowedPath = (pathname, isEmployeePortal) =>
  (isEmployeePortal ? EMPLOYEE_ALLOWED : ADMIN_ALLOWED).some((p) => pathname === p);

export const policyRestricted = (policyStatus) =>
  !!policyStatus?.enforcement_enabled && (policyStatus?.pending_count || 0) > 0;

// Route guard (rendered inside the layout): while acknowledgements are pending,
// only allowlisted pages render. Restricted pages wait for a fresh status check.
export const PolicyGate = ({ children, employeePortal }) => {
  const { policyStatus, refreshPolicyStatus } = useAuth();
  const location = useLocation();
  const lastToast = useRef(0);
  const [checkedPath, setCheckedPath] = useState(null);
  const allowedHere = isPolicyAllowedPath(location.pathname, employeePortal);
  const needsFreshCheck = !allowedHere && (!policyStatus.loaded || policyStatus.enforcement_enabled);

  useEffect(() => {
    let live = true;
    refreshPolicyStatus().finally(() => { if (live) setCheckedPath(location.pathname); });
    return () => { live = false; };
  }, [location.pathname, refreshPolicyStatus]);

  const waiting = needsFreshCheck && checkedPath !== location.pathname;
  const blocked = !waiting && !allowedHere && policyRestricted(policyStatus);

  useEffect(() => {
    if (!blocked || Date.now() - lastToast.current < 1500) return;
    lastToast.current = Date.now();
    toast.warning(
      `Policy acknowledgement is required. You have ${policyStatus.pending_count} pending ${policyStatus.pending_count === 1 ? 'policy' : 'policies'} to review and acknowledge before accessing this module.`,
      { id: 'policy-ack-required' },
    );
  }, [blocked, policyStatus.pending_count]);

  if (waiting) {
    return (
      <div className="flex items-center justify-center py-24" data-testid="policy-gate-loading">
        <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-[#0b1f3b]"></div>
      </div>
    );
  }
  if (blocked) {
    const target = employeePortal ? EMPLOYEE_POLICY_PATH : ADMIN_POLICY_PATH;
    return <Navigate to={target} replace state={{ policyReturnTo: location.pathname + location.search }} />;
  }
  return children;
};

export default PolicyGate;
