import { Languages } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useAuth } from "@/auth/AuthContext";
import { Logo } from "@/components/layout/AppShell";
import { Button, Field, InlineError, Input } from "@/components/ui";
import { LANGUAGES, useI18n } from "@/i18n";

/** Demo builds fill the form with the demo administrator, so signing in is a single Enter. Production builds are
 *  built without these variables and show an empty form. */
const DEMO_EMAIL = import.meta.env.VITE_DEMO_LOGIN_EMAIL ?? "";
const DEMO_PASSWORD = import.meta.env.VITE_DEMO_LOGIN_PASSWORD ?? "";
const DEMO_LOGIN = DEMO_EMAIL !== "" && DEMO_PASSWORD !== "";

export function LoginPage() {
  const { status, login } = useAuth();
  const { t, language, setLanguage } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const [email, setEmail] = useState(DEMO_LOGIN ? DEMO_EMAIL : "");
  const [password, setPassword] = useState(DEMO_LOGIN ? DEMO_PASSWORD : "");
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

  const steps = [
    { key: "detect", dot: "bg-bad" },
    { key: "explain", dot: "bg-ai" },
    { key: "approve", dot: "bg-warn" },
    { key: "verify", dot: "bg-ok" },
  ] as const;

  return (
    <div className="grid min-h-full bg-surface-0 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]">
      {/* What the product does, in the colours the dashboard uses for it: red a problem, violet the AI, amber a
          person decides, green healthy. */}
      <section className="ao-dots relative hidden flex-col justify-between overflow-hidden border-r border-border px-12 py-10 lg:flex xl:px-16">
        <div aria-hidden className="pointer-events-none absolute -left-40 top-1/3 size-[620px] rounded-full bg-[radial-gradient(closest-side,color-mix(in_oklab,var(--color-ai)_16%,transparent),transparent)]" />
        <div className="relative flex items-center gap-2.5">
          <Logo />
          <span className="text-[15px] font-semibold tracking-tight">AgentOps</span>
        </div>
        <div className="relative max-w-xl space-y-8 py-12">
          <p className="font-mono text-xs uppercase tracking-[0.14em] text-ai">{t("login.hero.eyebrow")}</p>
          <h2 className="font-display text-[clamp(2.2rem,3.4vw,3.4rem)] font-semibold leading-[1.05] tracking-[-0.03em] text-balance">{t("login.hero.title")}</h2>
          <p className="max-w-lg text-[17px] leading-relaxed text-muted text-pretty">{t("login.hero.body")}</p>
          <ol className="relative grid gap-5 pt-2 sm:grid-cols-2">
            {steps.map((step, i) => (
              <li key={step.key} className="flex gap-3.5 rounded-2xl border border-border bg-surface-1/70 p-4">
                <span className={`mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full font-mono text-[11px] font-semibold text-primary-fg ${step.dot}`}>{i + 1}</span>
                <span className="space-y-1">
                  <span className="block text-[15px] font-semibold">{t(`login.step.${step.key}`)}</span>
                  <span className="block text-[13px] leading-relaxed text-muted">{t(`login.step.${step.key}.body`)}</span>
                </span>
              </li>
            ))}
          </ol>
        </div>
        <p className="relative text-xs text-muted">{t("login.footer")}</p>
      </section>

      <div className="flex flex-col items-center justify-center px-4 py-12">
        <main className="w-full max-w-[380px]">
          <div className="mb-6 flex items-center gap-2 lg:hidden">
            <Logo />
            <span className="text-sm font-semibold tracking-tight">AgentOps</span>
          </div>
          <p className="mb-6 text-[15px] leading-relaxed text-muted lg:hidden">{t("login.hero.title")}</p>
          <div className="rounded-2xl border border-border bg-surface-1 p-7 shadow-[0_30px_80px_rgba(0,0,0,0.35)]">
            <h1 className="font-display text-2xl font-semibold tracking-tight">{t("login.title")}</h1>
            <p className="mt-1 text-[13px] text-muted">{t("login.subtitle")}</p>
            <form className="mt-6 space-y-3.5" onSubmit={submit}>
              <Field label={t("login.email")}>
                {(id) => <Input id={id} type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />}
              </Field>
              <Field label={t("login.password")}>
                {(id) => (
                  <Input id={id} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
                )}
              </Field>
              {DEMO_LOGIN && <p className="text-xs text-muted">{t("login.demoFilled")}</p>}
              <InlineError error={error} />
              {/* With the demo account filled in, the button has the focus: Enter signs in. */}
              <Button type="submit" variant="primary" size="lg" className="w-full" loading={busy} autoFocus={DEMO_LOGIN}>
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
    </div>
  );
}
