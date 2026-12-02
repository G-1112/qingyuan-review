import { useState } from "react";
import { api, setSessionToken } from "../api";

export function GateScreen({ onPass }: { onPass: () => void }) {
  const [username, setUsername] = useState("reviewer");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 p-6">
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            const r = await api.login(username, password);
            setSessionToken(r.token);
            onPass();
          } catch (err) {
            setError(err instanceof Error ? err.message : "登录失败");
          } finally {
            setBusy(false);
          }
        }}
        className="w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-8 shadow-lg"
      >
        <h1 className="text-xl font-bold text-slate-900">清源审校 · 评审登录</h1>
        <p className="mt-1 text-sm text-slate-500">本演示实例已开启访问门禁</p>
        <input
          className="mt-6 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-sky-500 focus:outline-none"
          placeholder="账号"
          aria-label="账号"
          autoComplete="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
        />
        <input
          className="mt-3 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-sky-500 focus:outline-none"
          placeholder="口令"
          aria-label="口令"
          autoComplete="current-password"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
        <button
          disabled={busy}
          className="mt-5 w-full rounded-lg bg-sky-600 py-2 text-sm font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
        >
          {busy ? "登录中…" : "进入"}
        </button>
      </form>
    </div>
  );
}
