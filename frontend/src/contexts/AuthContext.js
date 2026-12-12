import { createContext, useContext, useState, useEffect, useCallback } from 'react';
import axios from 'axios';

const AuthContext = createContext(null);

const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

// ============================================================================
// FEATURE FLAG — Onboarding gate
// ----------------------------------------------------------------------------
// When FALSE, the document-onboarding step is DISABLED app-wide: no employee is
// ever redirected to /employee/onboarding and everyone gets direct, full HRMS
// access immediately after login (regardless of their document-verification
// state). The Onboarding/Verification pages still exist and work — they are
// just no longer a mandatory gate.
//
// To RE-ENABLE the mandatory onboarding flow later, set this back to `true`.
// ============================================================================
const ONBOARDING_ENABLED = false;

// ============================================================================
// SECURITY — Access token (short-lived, ~10 min) + rotating refresh token.
// Access token is attached to every API request; on a 401 the interceptor
// silently calls /auth/refresh ONCE and retries. Logout revokes the session
// server-side, so old tokens stop working immediately.
// ============================================================================
export const TOKEN_KEY = 'blubridge_token';
export const REFRESH_TOKEN_KEY = 'blubridge_refresh_token';
// 30-minute inactivity timeout. The BACKEND is the source of truth (it slides
// `last_activity_at` on every real authenticated request and returns 401 once
// the window is exhausted). This local clock only mirrors backend activity —
// it is fed by actual API calls, never by mouse/keyboard events — so an idle
// open tab is signed out promptly instead of sitting on stale HRMS data.
export const LAST_ACTIVITY_KEY = 'blubridge_last_activity';
export const SESSION_EXPIRED_KEY = 'blubridge_session_expired_msg';
export const INACTIVITY_LIMIT_MS = 30 * 60 * 1000;
// Timer-driven background polls must not count as user activity (mirrors
// NON_ACTIVITY_PATHS on the backend).
const BACKGROUND_POLL_PATHS = ['/notifications/unread-count', '/dashboard/birthdays'];

// Bare client (NO interceptors) for refresh/logout calls — avoids loops.
const bareAxios = axios.create();

// Single-flight refresh: concurrent 401s share one refresh request.
let refreshPromise = null;
const refreshAuthTokens = () => {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      const rt = localStorage.getItem(REFRESH_TOKEN_KEY);
      if (!rt) throw new Error('No refresh token');
      const { data } = await bareAxios.post(`${API}/auth/refresh`, { refresh_token: rt });
      localStorage.setItem(TOKEN_KEY, data.token);
      localStorage.setItem(REFRESH_TOKEN_KEY, data.refresh_token); // rotated
      return data.token;
    })().finally(() => { refreshPromise = null; });
  }
  return refreshPromise;
};

const clearStoredAuth = () => {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
};

const isOurApi = (url) => !!url && (url.startsWith(API) || url.startsWith('/api'));
const AUTH_ENDPOINTS = ['/auth/login', '/auth/refresh', '/auth/logout'];
const isAuthEndpoint = (url) => AUTH_ENDPOINTS.some((p) => (url || '').includes(p));

// Attach the CURRENT access token to every backend request (overrides any
// stale token a page captured before a silent refresh happened).
axios.interceptors.request.use((config) => {
  if (isOurApi(config.url) && !isAuthEndpoint(config.url)) {
    const t = localStorage.getItem(TOKEN_KEY);
    if (t) config.headers.Authorization = `Bearer ${t}`;
    // Mirror the backend activity clock: real API calls slide the window,
    // timer-driven polls do not.
    if (t && !BACKGROUND_POLL_PATHS.some((p) => config.url.includes(p))) {
      localStorage.setItem(LAST_ACTIVITY_KEY, String(Date.now()));
    }
  }
  return config;
});

// Mandatory policy acknowledgement: normalise the structured 403 so existing
// `detail` toasts stay strings, and tell the app to re-check its status.
export const POLICY_ACK_CODE = 'POLICY_ACKNOWLEDGEMENT_REQUIRED';
export const POLICY_ACK_EVENT = 'policy-ack-required';
axios.interceptors.response.use(
  (res) => res,
  (error) => {
    const data = error?.response?.data;
    if (error?.response?.status === 403 && data?.detail?.code === POLICY_ACK_CODE) {
      data.code = POLICY_ACK_CODE;
      data.pending_count = data.detail.pending_count;
      data.detail = data.detail.message;
      window.dispatchEvent(new CustomEvent(POLICY_ACK_EVENT, { detail: { pending_count: data.pending_count } }));
    } else if (['POLICY_VERSION_STALE', 'POLICY_NOT_VIEWED'].includes(data?.detail?.code)) {
      data.code = data.detail.code;
      data.detail = data.detail.message;
    }
    return Promise.reject(error);
  }
);

// On 401 (expired access token or revoked session): refresh once, retry once.
// If refresh fails, clear auth state and send the user to login.
axios.interceptors.response.use(
  (res) => res,
  async (error) => {
    const { config, response } = error;
    // Backend declared the session dead through inactivity: do NOT try to
    // refresh — clear everything and send the user to login with a message.
    if (response?.status === 401 && /inactivity/i.test(response?.data?.detail || '')) {
      clearStoredAuth();
      localStorage.removeItem(LAST_ACTIVITY_KEY);
      sessionStorage.setItem(SESSION_EXPIRED_KEY, response.data.detail);
      if (window.location.pathname !== '/login') window.location.href = '/login';
      return Promise.reject(error);
    }
    if (
      response?.status === 401 &&
      config &&
      isOurApi(config.url) &&
      !isAuthEndpoint(config.url) &&
      !config._authRetried
    ) {
      const hadSession = !!localStorage.getItem(TOKEN_KEY);
      try {
        const newToken = await refreshAuthTokens();
        config._authRetried = true;
        config.headers = { ...config.headers, Authorization: `Bearer ${newToken}` };
        return axios(config);
      } catch (_) {
        clearStoredAuth();
        if (hadSession && window.location.pathname !== '/login') {
          window.location.href = '/login';
        }
      }
    }
    return Promise.reject(error);
  }
);

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [token, setToken] = useState(localStorage.getItem(TOKEN_KEY));
  // Centralized avatar cache: { employee_id: avatar_url }. Single source of
  // truth for all admin modules (Attendance, Leave, Verification, etc.) so
  // they can render the correct photo without each endpoint having to
  // enrich its own response with avatar URLs.
  const [avatarMap, setAvatarMap] = useState({});
  // Authoritative pending-acknowledgement state from the backend.
  const [policyStatus, setPolicyStatus] = useState({ enforcement_enabled: false, pending_count: 0, pending: [], loaded: false });

  const refreshPolicyStatus = useCallback(async () => {
    if (!localStorage.getItem(TOKEN_KEY)) return null;
    try {
      const { data } = await axios.get(`${API}/policy-compliance/status`);
      const next = { ...data, loaded: true };
      setPolicyStatus(next);
      return next;
    } catch (_) {
      // Network failure: don't hang the UI — the backend still enforces on every API call.
      setPolicyStatus((prev) => ({ ...prev, loaded: true }));
      return null;
    }
  }, []);

  useEffect(() => {
    if (!user) return undefined;
    refreshPolicyStatus();
    const onRequired = () => refreshPolicyStatus();
    window.addEventListener(POLICY_ACK_EVENT, onRequired);
    window.addEventListener('focus', onRequired);
    return () => {
      window.removeEventListener(POLICY_ACK_EVENT, onRequired);
      window.removeEventListener('focus', onRequired);
    };
  }, [user, refreshPolicyStatus]);

  const refreshAvatars = useCallback(async (tk) => {
    const useToken = tk || token || localStorage.getItem(TOKEN_KEY);
    if (!useToken) return;
    try {
      const resp = await axios.get(`${API}/employee-avatars`, {
        headers: { Authorization: `Bearer ${useToken}` },
      });
      setAvatarMap(resp.data || {});
    } catch (e) {
      // Non-fatal — admin pages will just show initials.
      console.warn('Avatar map fetch failed:', e?.response?.status);
    }
  }, [token]);

  // Public helper so any component can synchronously read the avatar by id.
  const getAvatarById = useCallback(
    (employeeId) => (employeeId ? avatarMap[employeeId] || null : null),
    [avatarMap]
  );

  useEffect(() => {
    const initAuth = async () => {
      const savedToken = localStorage.getItem(TOKEN_KEY);
      if (savedToken) {
        // INACTIVITY GUARD (page refresh / reopened tab): a session idle for
        // more than 30 minutes must NOT be silently resumed or refreshed.
        const last = parseInt(localStorage.getItem(LAST_ACTIVITY_KEY) || '0', 10);
        if (last && Date.now() - last > INACTIVITY_LIMIT_MS) {
          try {
            await bareAxios.post(`${API}/auth/logout`, {}, {
              headers: { Authorization: `Bearer ${savedToken}` },
            });
          } catch (_) { /* best-effort revoke */ }
          clearStoredAuth();
          localStorage.removeItem(LAST_ACTIVITY_KEY);
          setToken(null);
          setLoading(false);
          return;
        }
        try {
          // The response interceptor transparently refreshes an expired
          // access token here, so a returning user stays signed in.
          const response = await axios.get(`${API}/auth/me`);
          setUser(response.data);
          setToken(localStorage.getItem(TOKEN_KEY));
          // Hydrate avatar cache on app boot.
          refreshAvatars(localStorage.getItem(TOKEN_KEY));
        } catch (error) {
          console.error('Auth init error:', error);
          clearStoredAuth();
          setToken(null);
        }
      }
      setLoading(false);
    };
    initAuth();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const login = async (username, password) => {
    try {
      // The live server can be briefly unreachable while it restarts/wakes up:
      // retry only network/5xx gateway failures (never a wrong-password 401).
      let response;
      for (let attempt = 1; ; attempt += 1) {
        try {
          response = await axios.post(`${API}/auth/login`, { username, password }, { timeout: 30000 });
          break;
        } catch (err) {
          const st = err?.response?.status;
          const transient = !err?.response || [502, 503, 504].includes(st);
          if (!transient || attempt >= 3) throw err;
          await new Promise((r) => setTimeout(r, 2500 * attempt));
        }
      }
      const { token: newToken, refresh_token: newRefresh, user: userData } = response.data;
      localStorage.setItem(TOKEN_KEY, newToken);
      if (newRefresh) localStorage.setItem(REFRESH_TOKEN_KEY, newRefresh);
      setToken(newToken);
      setUser(userData);
      // Hydrate avatar cache immediately after login.
      refreshAvatars(newToken);
      return { success: true, user: userData };
    } catch (error) {
      return {
        success: false,
        error: error.response?.data?.detail
          || (!error.response || [502, 503, 504].includes(error.response?.status)
            ? 'Server is not reachable right now. Please check your internet and try again in a minute.'
            : 'Login failed')
      };
    }
  };

  const logout = async () => {
    // Revoke the session server-side FIRST so the old access/refresh tokens
    // are dead even if someone copied them. Local cleanup always runs.
    const t = localStorage.getItem(TOKEN_KEY);
    try {
      if (t) {
        await bareAxios.post(`${API}/auth/logout`, {}, {
          headers: { Authorization: `Bearer ${t}` },
        });
      }
    } catch (_) {
      // Best-effort — even if the network call fails we clear local state.
    }
    clearStoredAuth();
    localStorage.removeItem(LAST_ACTIVITY_KEY);
    setToken(null);
    setUser(null);
    setAvatarMap({});
    setPolicyStatus({ enforcement_enabled: false, pending_count: 0, pending: [], loaded: false });
  };

  // ===== 30-MINUTE INACTIVITY TIMEOUT (client mirror) =====
  // Authority lives on the backend (`enforce_session_activity` in server.py).
  // This watchdog only reacts to the SAME signal the backend uses — the time
  // of the last real authenticated API call — so an idle tab is cleared even
  // if the user never triggers another request. Mouse/keyboard activity does
  // NOT extend the session.
  useEffect(() => {
    if (!user) return undefined;
    if (!localStorage.getItem(LAST_ACTIVITY_KEY)) {
      localStorage.setItem(LAST_ACTIVITY_KEY, String(Date.now()));
    }
    const isExpired = () => {
      const last = parseInt(localStorage.getItem(LAST_ACTIVITY_KEY) || '0', 10);
      return !!last && Date.now() - last > INACTIVITY_LIMIT_MS;
    };
    const watchdog = setInterval(async () => {
      if (!isExpired()) return;
      sessionStorage.setItem(
        SESSION_EXPIRED_KEY,
        'Your session expired due to 30 minutes of inactivity. Please log in again.'
      );
      await logout();               // existing flow: server revoke + local cleanup
      localStorage.removeItem(LAST_ACTIVITY_KEY);
      // Route guards usually navigate to /login on their own; only force a
      // hard redirect if that did not happen (a hard reload here would wipe
      // the expiry toast the login page has just shown).
      setTimeout(() => {
        if (window.location.pathname !== '/login') window.location.href = '/login';
      }, 600);
    }, 30000);
    return () => clearInterval(watchdog);
  }, [user]); // eslint-disable-line react-hooks/exhaustive-deps

  const updateUser = useCallback((updates) => {
    setUser(prev => {
      if (!prev) return prev;
      // Skip the state update if nothing actually changed — prevents
      // re-render storms when callers (e.g. EmployeeProfile.fetchProfile)
      // call updateUser inside an effect.
      const next = { ...prev, ...updates };
      let changed = false;
      for (const k of Object.keys(updates || {})) {
        if (prev[k] !== updates[k]) { changed = true; break; }
      }
      return changed ? next : prev;
    });
  }, []);

  // Always read the CURRENT token — a silent refresh may have rotated it
  // after this component captured `token` state.
  const getAuthHeaders = useCallback(() => ({
    Authorization: `Bearer ${localStorage.getItem(TOKEN_KEY) || token}`
  }), [token]);

  // Check if user needs onboarding
  const needsOnboarding = () => {
    // Onboarding gate globally disabled — open HRMS access for all users.
    if (!ONBOARDING_ENABLED) return false;
    if (!user) return false;
    if (user.role !== 'employee') return false;
    return user.onboarding_status !== 'approved' && !user.onboarding_completed;
  };

  // Temporary 14-day document-verification bypass for newly created employees.
  // Returns true ONLY for users whose `documents_bypassed_until` (set at
  // creation by the backend) is still in the future. Existing employees and
  // admins are unaffected because the flag is missing on their records.
  const isWithinDocumentBypass = () => {
    if (!user) return false;
    const ts = user.documents_bypassed_until;
    if (!ts) return false;
    const exp = new Date(ts);
    if (Number.isNaN(exp.getTime())) return false;
    return exp.getTime() > Date.now();
  };

  return (
    <AuthContext.Provider value={{ user, token, loading, login, logout, getAuthHeaders, updateUser, needsOnboarding, isWithinDocumentBypass, avatarMap, getAvatarById, refreshAvatars, policyStatus, refreshPolicyStatus }}>
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
};
