import "./styles/upstream-app.css";
import "./styles/app-plugins.css";
import "./styles/upstream-social.css";
import "./styles/app.css";
import "./styles/social.css";
import React, { Component, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { PrefsProvider } from "./prefs";
import { applyTheme, loadTheme } from "./i18n";

applyTheme(loadTheme());

/** Last line of defence: a render error must not blank the whole page. */
class RootErrorBoundary extends Component<{ children?: ReactNode }, { error: string }> {
  state = { error: "" };
  static getDerivedStateFromError(err: unknown) {
    return { error: err instanceof Error ? err.message : String(err) };
  }
  componentDidCatch(err: unknown) {
    if (typeof console !== "undefined") console.error("app render failed", err);
  }
  render() {
    if (this.state.error) {
      return (
        <div style={{ padding: 24, fontFamily: "system-ui, sans-serif" }}>
          <h3>界面渲染出错</h3>
          <pre style={{ whiteSpace: "pre-wrap", color: "#b42318" }}>{this.state.error}</pre>
          <button type="button" onClick={() => window.location.reload()}>
            重新加载
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <RootErrorBoundary>
      <PrefsProvider>
        <App />
      </PrefsProvider>
    </RootErrorBoundary>
  </React.StrictMode>,
);

