import { useQueryClient } from "@tanstack/react-query";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { refreshSession, setSessionExpiredHandler, tokens } from "@/api/client";
import { auth } from "@/api/endpoints";
import type { Me } from "@/api/types";
import { hasAll, type PermissionName } from "@/lib/permissions";

type Status = "loading" | "authenticated" | "anonymous";

interface AuthValue {
  status: Status;
  user: Me | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  can: (...permissions: PermissionName[]) => boolean;
}

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUser] = useState<Me | null>(null);

  const reset = useCallback(() => {
    tokens.clear();
    setUser(null);
    setStatus("anonymous");
    queryClient.clear();
  }, [queryClient]);

  // Restore the session after a reload: the refresh token survives in sessionStorage.
  useEffect(() => {
    setSessionExpiredHandler(reset);
    let cancelled = false;
    (async () => {
      if (!tokens.refreshToken || !(await refreshSession())) {
        if (!cancelled) setStatus("anonymous");
        return;
      }
      try {
        const me = await auth.me();
        if (!cancelled) {
          setUser(me);
          setStatus("authenticated");
        }
      } catch {
        if (!cancelled) reset();
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [reset]);

  const login = useCallback(async (email: string, password: string) => {
    tokens.set(await auth.login(email, password));
    setUser(await auth.me());
    setStatus("authenticated");
  }, []);

  const logout = useCallback(async () => {
    const refresh = tokens.refreshToken;
    if (refresh) await auth.logout(refresh).catch(() => undefined);
    reset();
  }, [reset]);

  const value = useMemo<AuthValue>(
    () => ({ status, user, login, logout, can: (...p) => hasAll(user?.permissions, ...p) }),
    [status, user, login, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}
