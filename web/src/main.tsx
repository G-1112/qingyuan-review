import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./index.css";

// 平台会在响应头追加 CSP 通配符并剥离 X-Frame-Options，
// 这里做 frame-busting 兜底，避免页面被第三方 iframe 嵌套。
if (window.top && window.top !== window.self) {
  try {
    window.top.location.href = window.location.href;
  } catch {
    /* 跨域 iframe 无法改写父页面，交由浏览器策略处理 */
  }
}

class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { error: Error | null }
> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (this.state.error) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-slate-100 p-6">
          <div className="max-w-md rounded-2xl border border-red-200 bg-white p-6 shadow">
            <h1 className="text-lg font-bold text-slate-900">页面出错了</h1>
            <p className="mt-2 text-sm text-slate-600">
              请刷新重试；若仍失败，请把控制台错误发给开发同学。
            </p>
            <button
              onClick={() => window.location.reload()}
              className="mt-4 rounded-lg bg-sky-600 px-4 py-2 text-sm font-semibold text-white"
            >
              刷新页面
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>
);
