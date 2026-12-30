import { useMutation, useQueryClient, useSuspenseQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Navigate, useSearchParams } from "react-router";
import { call, errorMessage, http } from "@/api/client";
import { meQuery } from "@/api/queries";
import { Mark } from "@/features/shell/Mark";

/** Only same-site paths, so a crafted link cannot send someone elsewhere after sign-in. */
function safeNext(next: string | null): string {
  return next?.startsWith("/") && !next.startsWith("//") && !next.includes("\\") ? next : "/";
}

export function AuthPage({ mode }: { mode: "sign-in" | "sign-up" }) {
  const signUp = mode === "sign-up";
  const { data: me } = useSuspenseQuery(meQuery);
  const client = useQueryClient();
  const [params] = useSearchParams();
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const submit = useMutation({
    mutationFn: () =>
      call(
        signUp
          ? http.POST("/v1/auth/register", { body: form })
          : http.POST("/v1/auth/login", { body: { email: form.email, password: form.password } }),
      ),
    onSuccess: (user) => client.setQueryData(meQuery.queryKey, user),
  });
  if (me) return <Navigate to={safeNext(params.get("next"))} replace />;

  const field = (key: keyof typeof form) => ({
    id: key,
    value: form[key],
    required: true,
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [key]: e.target.value }),
  });
  const query = params.size ? `?${params}` : "";

  return (
    <main className="auth" id="main">
      <title>{signUp ? "Create an account · Cortex Studio" : "Sign in · Cortex Studio"}</title>
      <section className="auth-story">
        <Mark />
        <h1>Engineer how intelligence behaves.</h1>
        <p>Define what your model sees, what it may do, and what happens when things go wrong.</p>
        <svg viewBox="0 0 520 220" preserveAspectRatio="xMinYMid" aria-hidden>
          {(["sees", "behaves", "allowed", "fails", "proof"] as const).map((group, i) => (
            <path key={group} className={`wire-${group}`} pathLength={1} style={{ animationDelay: `${i * 90}ms` }} d={`M0 ${20 + i * 45}C220 ${20 + i * 45} 180 ${92 + i * 9} 400 ${92 + i * 9}`} />
          ))}
          <rect x="400" y="72" width="92" height="76" rx="8" />
          <text x="446" y="115" textAnchor="middle">Model</text>
        </svg>
      </section>
      <section className="auth-form">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            submit.mutate();
          }}
        >
          <h2>{signUp ? "Create an account" : "Sign in"}</h2>
          {signUp && (
            <div className="field">
              <label htmlFor="name">Name</label>
              <input {...field("name")} autoComplete="name" maxLength={80} />
            </div>
          )}
          <div className="field">
            <label htmlFor="email">Email</label>
            <input {...field("email")} type="email" autoComplete="email" />
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <input {...field("password")} type="password" autoComplete={signUp ? "new-password" : "current-password"} minLength={signUp ? 10 : undefined} maxLength={200} aria-describedby={signUp ? "password-hint" : undefined} />
            {signUp && <p className="hint" id="password-hint">At least 10 characters.</p>}
          </div>
          {submit.error && <p className="form-error" role="alert">{errorMessage(submit.error)}</p>}
          <button type="submit" className="button primary wide" disabled={submit.isPending}>
            {signUp ? "Create account" : "Sign in"}
          </button>
          <p className="hint">
            {signUp ? "Already have an account? " : "New here? "}
            <Link to={(signUp ? "/sign-in" : "/sign-up") + query} onClick={() => submit.reset()}>
              {signUp ? "Sign in" : "Create an account"}
            </Link>
          </p>
        </form>
      </section>
    </main>
  );
}
