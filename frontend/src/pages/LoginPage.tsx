import { Activity, Bot, CheckCircle2, Eye, Hand, Languages, ShieldCheck, Siren, Sparkles, Wrench } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useAuth } from "@/auth/AuthContext";
import { Button, Field, InlineError, Input, Stepper } from "@/components/ui";
import { LANGUAGES, useI18n } from "@/i18n";
import { cn } from "@/lib/cn";
import { incidentSteps } from "@/lib/narrative";

const DEMO_ICONS = [Siren, Bot, Hand, Wrench, CheckCircle2];

/** An illustrated, looping example of one incident going from detection to resolution. */
function FlowIllustration() {
  const { t } = useI18n();
  const [stage, setStage] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setStage((s) => (s + 1) % 5), 2200);
    return () => clearInterval(timer);
  }, []);
  const lines = [t("login.demo.0"), t("login.demo.1"), t("login.demo.2"), t("login.demo.3"), t("login.demo.4")];
  const Icon = DEMO_ICONS[stage] ?? Siren;
  return (
    <div className="animate-float relative rounded-2xl border border-white/15 bg-white/10 p-5 text-white shadow-2xl backdrop-blur-md">
      <div className="flex items-center justify-between">
        <span className="text-xs font-medium uppercase tracking-wider text-white/70">{t("login.demo.label")}</span>
        <span className="rounded-full bg-white/15 px-2 py-0.5 text-[11px] text-white/80">payment-service</span>
      </div>
      <div className="mt-4 [&_*]:!text-white/90">
        <Stepper steps={incidentSteps(t)} current={stage === 4 ? 5 : stage} compact />
      </div>
      <div key={stage} className="animate-fade-up mt-4 flex items-start gap-3">
        <span className={cn("flex size-9 shrink-0 items-center justify-center rounded-xl", stage === 4 ? "bg-emerald-400/90" : stage === 2 ? "bg-amber-400/90" : "bg-white/20")}>
          <Icon className="size-[18px]" aria-hidden />
        </span>
        <div>
          <p className="text-sm font-semibold">{incidentSteps(t)[stage]?.label}</p>
          <p className="mt-0.5 text-sm text-white/75">{lines[stage]}</p>
        </div>
      </div>
    </div>
  );
}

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

  const points = [
    { icon: Eye, text: t("login.point.watch") },
    { icon: Sparkles, text: t("login.point.ai") },
    { icon: ShieldCheck, text: t("login.point.human") },
  ];

  return (
    <div className="grid min-h-full lg:grid-cols-2">
      <aside className="relative hidden overflow-hidden bg-[linear-gradient(135deg,#312e81,#4f46e5_45%,#0891b2)] p-12 text-white lg:flex lg:flex-col">
        <div className="pointer-events-none absolute -left-24 -top-24 size-96 rounded-full bg-white/10 blur-3xl" aria-hidden />
        <div className="pointer-events-none absolute -bottom-32 -right-16 size-[28rem] rounded-full bg-cyan-300/20 blur-3xl" aria-hidden />
        <div className="relative flex items-center gap-3">
          <span className="flex size-11 items-center justify-center rounded-xl bg-white/15 backdrop-blur">
            <Activity className="size-6" />
          </span>
          <span className="text-xl font-bold tracking-tight">AgentOps</span>
        </div>
        <div className="relative mt-auto max-w-lg">
          <h2 className="text-4xl font-semibold leading-tight tracking-tight">{t("login.headline")}</h2>
          <p className="mt-4 text-[15px] leading-relaxed text-white/80">{t("login.subhead")}</p>
          <ul className="mt-6 space-y-3">
            {points.map((p) => (
              <li key={p.text} className="flex gap-3 text-[15px] text-white/90">
                <p.icon className="mt-0.5 size-5 shrink-0 text-cyan-200" aria-hidden />
                {p.text}
              </li>
            ))}
          </ul>
          <div className="mt-10">
            <FlowIllustration />
          </div>
        </div>
      </aside>
      <main className="flex items-center justify-center px-4 py-12">
        <div className="w-full max-w-sm animate-fade-up">
          <div className="mb-8 flex items-start justify-between gap-3">
            <div>
              <span className="bg-brand mb-5 flex size-11 items-center justify-center rounded-xl text-white shadow-[0_8px_24px_-8px_rgba(79,70,229,0.7)] lg:hidden">
                <Activity className="size-6" />
              </span>
              <h1 className="text-2xl font-semibold tracking-tight">{t("login.title")}</h1>
              <p className="mt-1 text-sm text-muted">{t("login.subtitle")}</p>
            </div>
            <label className="flex items-center gap-1 rounded-lg border border-border bg-surface-1 px-2 py-1 text-sm text-muted">
              <Languages className="size-4" aria-hidden />
              <select
                aria-label={t("header.language")}
                value={language}
                onChange={(e) => setLanguage(e.target.value as typeof language)}
                className="bg-transparent text-sm text-fg focus:outline-none"
              >
                {LANGUAGES.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
              </select>
            </label>
          </div>
          <form className="space-y-4" onSubmit={submit}>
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
      </main>
    </div>
  );
}
