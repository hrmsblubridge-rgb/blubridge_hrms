import { useCallback, useEffect, useRef, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ShieldAlert } from 'lucide-react';
import { useAuth } from '../contexts/AuthContext';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from './ui/dialog';
import { Button } from './ui/button';

export const EMPLOYEE_POLICY_PATH = '/employee/policies';
export const ADMIN_POLICY_PATH = '/policies';
export const POLICY_BLOCK_EVENT = 'policy-ack-blocked';

const EMPLOYEE_ALLOWED = ['/employee/dashboard', '/employee/policies', '/employee/documents',
  '/employee/onboarding', '/employee/profile'];
const ADMIN_ALLOWED = ['/dashboard', '/policies', '/policies/acknowledgements', '/change-password'];

export const isPolicyAllowedPath = (pathname, isEmployeePortal) =>
  (isEmployeePortal ? EMPLOYEE_ALLOWED : ADMIN_ALLOWED).some((p) => pathname === p);

export const policyRestricted = (policyStatus) =>
  !!policyStatus?.enforcement_enabled && !policyStatus?.exempt && (policyStatus?.pending_count || 0) > 0;

// Route guard (rendered inside the layout): while acknowledgements are pending,
// only allowlisted pages render. Restricted pages wait for a fresh status check.
export const PolicyGate = ({ children, employeePortal }) => {
  const { policyStatus, refreshPolicyStatus } = useAuth();
  const location = useLocation();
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
    if (!blocked) return;
    window.dispatchEvent(new CustomEvent(POLICY_BLOCK_EVENT, {
      detail: { pending_count: policyStatus.pending_count },
    }));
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

// Single global popup shown when a restricted navigation attempt (or a blocked API
// call) happens. One dialog instance, so redirects/re-renders cannot stack popups.
export const PolicyAckRequiredDialog = () => {
  const { user } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const openRef = useRef(false);

  const show = useCallback(() => {
    if (openRef.current) return;
    openRef.current = true;
    setOpen(true);
  }, []);

  // Only a real restricted-navigation attempt opens the popup. A background
  // API rejection must never surface one (no popups from rendering/redirects).
  useEffect(() => {
    if (!user) return undefined;
    window.addEventListener(POLICY_BLOCK_EVENT, show);
    return () => window.removeEventListener(POLICY_BLOCK_EVENT, show);
  }, [user, show]);

  const close = () => {
    openRef.current = false;
    setOpen(false);
  };

  const goToPolicies = () => {
    close();
    const target = user?.role === 'employee' ? EMPLOYEE_POLICY_PATH : ADMIN_POLICY_PATH;
    // Already on the acknowledgement page: keep the existing navigation state
    // (policyReturnTo) so the employee returns to the module they first tried.
    if (location.pathname !== target) navigate(target);
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && close()}>
      <DialogContent data-testid="policy-ack-required-dialog">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <ShieldAlert className="w-5 h-5 text-amber-600" /> Policy Acknowledgement Required
          </DialogTitle>
          <DialogDescription data-testid="policy-ack-required-message">
            To get full access to HRMS, you must acknowledge all applicable company policies.
            Please review and acknowledge the pending policies to continue.
          </DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button onClick={goToPolicies} className="bg-[#063c88] hover:bg-[#04274f]"
            data-testid="policy-ack-view-pending-btn">
            View Pending Policies
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

export default PolicyGate;
