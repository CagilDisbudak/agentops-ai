import { Languages } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useAuth } from "@/auth/AuthContext";
import { Logo } from "@/components/layout/AppShell";
import { Button, Field, InlineError, Input } from "@/components/ui";
import { LANGUAGES, useI18n } from "@/i18n";

export function LoginPage() {
  const { status, login } = useAuth();
  const { t, language, setLanguage } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const from = (location.state as { from?: string } | null)?.from ?? "/";

  if (status === "authenticated") return <Navigate to={from} replace />;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim(), password);
      navigate(from, { replace: true });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-full flex-col items-center justify-center bg-surface-0 px-4 py-12">
      <main className="w-full max-w-[360px]">
        <div className="mb-6 flex items-center gap-2">
          <Logo />
          <span className="text-sm font-semibold tracking-tight">AgentOps</span>
        </div>
        <div className="rounded-lg border border-border bg-surface-1 p-6">
          <h1 className="text-lg font-semibold tracking-tight">{t("login.title")}</h1>
          <p className="mt-0.5 text-[13px] text-muted">{t("login.subtitle")}</p>
          <form className="mt-5 space-y-3" onSubmit={submit}>
            <Field label={t("login.email")}>
              {(id) => <Input id={id} type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />}
            </Field>
            <Field label={t("login.password")}>
              {(id) => (
                <Input id={id} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
              )}
            </Field>
            <InlineError error={error} />
            <Button type="submit" variant="primary" size="lg" className="w-full" loading={busy}>
              {t("login.submit")}
            </Button>
          </form>
        </div>
        <div className="mt-4 flex items-center justify-between text-xs text-muted">
          <span>{t("app.tagline")}</span>
          <label className="flex items-center gap-1">
            <Languages className="size-3.5" aria-hidden />
            <select
              aria-label={t("header.language")}
              value={language}
              onChange={(e) => setLanguage(e.target.value as typeof language)}
              className="bg-transparent text-xs text-fg focus:outline-none"
            >
              {LANGUAGES.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
            </select>
          </label>
        </div>
      </main>
    </div>
  );
}
