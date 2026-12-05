import { Activity, Bot, Eye, Languages, ShieldCheck } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";

import { useAuth } from "@/auth/AuthContext";
import { Button, Card, Field, InlineError, Input } from "@/components/ui";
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

  const points = [
    { icon: Eye, text: t("login.point.watch") },
    { icon: Bot, text: t("login.point.ai") },
    { icon: ShieldCheck, text: t("login.point.human") },
  ];

  return (
    <div className="flex min-h-full items-center justify-center px-4 py-12">
      <div className="grid w-full max-w-4xl items-center gap-10 md:grid-cols-2">
        <div className="hidden md:block">
          <span className="flex size-12 items-center justify-center rounded-2xl bg-accent-strong text-white shadow-sm">
            <Activity className="size-6" />
          </span>
          <h2 className="mt-5 text-3xl font-semibold tracking-tight">{t("login.headline")}</h2>
          <p className="mt-3 text-[15px] leading-relaxed text-muted">{t("login.subhead")}</p>
          <ul className="mt-6 space-y-3">
            {points.map((p) => (
              <li key={p.text} className="flex gap-3 text-[15px]">
                <p.icon className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
                {p.text}
              </li>
            ))}
          </ul>
        </div>
        <Card className="w-full p-8">
          <div className="mb-6 flex items-start justify-between gap-3">
            <div>
              <h1 className="text-xl font-semibold">{t("login.title")}</h1>
              <p className="mt-1 text-sm text-muted">{t("login.subtitle")}</p>
            </div>
            <label className="flex items-center gap-1 text-sm text-muted">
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
        </Card>
      </div>
    </div>
  );
}
