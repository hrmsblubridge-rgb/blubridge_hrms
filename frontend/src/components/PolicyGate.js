import { useEffect, useRef } from 'react';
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

// Route guard: while acknowledgements are pending, only the allowlisted pages render.
export const PolicyGate = ({ children, employeePortal }) => {
  const { policyStatus, refreshPolicyStatus } = useAuth();
  const location = useLocation();
  const lastToast = useRef(0);

  useEffect(() => { refreshPolicyStatus(); }, [location.pathname, refreshPolicyStatus]);

  const blocked = policyRestricted(policyStatus) && !isPolicyAllowedPath(location.pathname, employeePortal);

  useEffect(() => {
    if (!blocked || Date.now() - lastToast.current < 1500) return;
    lastToast.current = Date.now();
    toast.warning(
      `Policy acknowledgement is required. You have ${policyStatus.pending_count} pending ${policyStatus.pending_count === 1 ? 'policy' : 'policies'} to review and acknowledge before accessing this module.`,
      { id: 'policy-ack-required' },
    );
  }, [blocked, policyStatus.pending_count]);

  // First status check must finish before a restricted page can mount and fire its API calls.
  if (!policyStatus.loaded && !isPolicyAllowedPath(location.pathname, employeePortal)) {
    return (
      <div className="min-h-screen bg-[#efede5] flex items-center justify-center" data-testid="policy-gate-loading">
        <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-[#0b1f3b]"></div>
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
