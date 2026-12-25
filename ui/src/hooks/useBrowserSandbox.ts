/** Browser sandbox open/close helpers for App. */
import { useCallback, type Dispatch, type MutableRefObject, type SetStateAction } from "react";
import { browserClose, fetchNetworkOnline } from "../api";
import { sanitizeBrowserUrl } from "../browser/urlDetect";
import type { BrowserOpenRequest } from "../components/BrowserPanel";
import { getDesktop } from "../desktopBridge";
import type { MsgKey } from "../i18n";
import type { SidePanel } from "../layoutPersist";
import type { UiMode } from "../uiMode";

export type BrowserSandboxDeps = {
  browserLiveUrlRef: MutableRefObject<string>;
  setBrowserOpenRequest: Dispatch<SetStateAction<BrowserOpenRequest | null>>;
  setSidePanel: Dispatch<SetStateAction<SidePanel>>;
  setExplorerCollapsed: Dispatch<SetStateAction<boolean>>;
  setExplorerWidth: Dispatch<SetStateAction<number>>;
  setToast: Dispatch<SetStateAction<string>>;
  uiMode: UiMode;
  t: (key: MsgKey, ...args: string[]) => string;
};

export function isPublicHttpUrl(url: string) {
  const u = String(url || "").trim().toLowerCase();
  if (!u.startsWith("http://") && !u.startsWith("https://")) return false;
  try {
    const host = new URL(u).hostname;
    if (!host || host === "localhost" || host === "127.0.0.1" || host === "[::1]" || host.endsWith(".localhost")) {
      return false;
    }
  } catch {
    return true;
  }
  return true;
}

export function useBrowserSandbox(deps: BrowserSandboxDeps) {
  const {
    browserLiveUrlRef,
    setBrowserOpenRequest,
    setSidePanel,
    setExplorerCollapsed,
    setExplorerWidth,
    setToast,
    uiMode,
    t,
  } = deps;

  const revealWorkbenchBrowser = () => {
    setSidePanel("browser");
    if (uiMode === "workbench") {
      setExplorerCollapsed(false);
      setExplorerWidth((w) => (w < 520 ? 640 : w));
    }
  };

  const closeBrowserSandbox = useCallback(() => {
    browserLiveUrlRef.current = "";
    setBrowserOpenRequest({
      url: "about:blank",
      nonce: Date.now(),
      alreadyDriven: true,
    });
    try {
      const desktop = getDesktop();
      if (desktop?.browser) {
        // Blank the live view so a workspace/session switch does not keep the old page.
        if (desktop.browser.navigate) void desktop.browser.navigate("about:blank").catch(() => undefined);
        if (desktop.browser.hide) void desktop.browser.hide();
      }
    } catch {
      /* ignore */
    }
    void browserClose().catch(() => undefined);
  }, [browserLiveUrlRef, setBrowserOpenRequest]);

  const openBrowserSandbox = async (url: string) => {
    const clean = sanitizeBrowserUrl(url) || url;
    if (!clean) {
      // Reveal-only: show the existing live view, do not loadURL.
      revealWorkbenchBrowser();
      // Bump nonce so an already-mounted BrowserPanel re-runs showLive/bounds
      // without navigating. Keep prior url if any.
      setBrowserOpenRequest((prev) => ({
        url: prev?.url || "about:blank",
        nonce: Date.now(),
        alreadyDriven: true,
      }));
      return;
    }
    if (isPublicHttpUrl(clean)) {
      const online = await fetchNetworkOnline();
      if (!online) {
        setToast(t("browserOfflineSkip") || "当前无法连接互联网，已跳过打开公网页面。");
        return;
      }
    }
    // Drive the Electron BrowserView immediately — do not wait for BrowserPanel
    // to mount (social modal may be closed). This is what leaves about:blank.
    // Mark alreadyDriven so BrowserPanel does NOT queue a second loadURL on
    // navChain (that second job often runs after search and rewinds to home).
    const desktop = getDesktop();
    let driven = false;
    if (desktop?.browser?.navigate && clean && clean !== "about:blank") {
      try {
        // Mirror desktop/main.mjs shallow-rewind guard so App-driven navigations
        // cannot erase an in-progress results/article page either.
        let cur = "";
        try {
          cur = String((await desktop.browser.getUrl?.()) || "");
        } catch {
          cur = "";
        }
        const skipRewind = (() => {
          try {
            if (!cur || cur === "about:blank" || cur.startsWith("chrome://")) return false;
            const pc = new URL(cur);
            const pt = new URL(clean);
            if (pc.protocol !== "http:" && pc.protocol !== "https:") return false;
            if (pt.protocol !== "http:" && pt.protocol !== "https:") return false;
            let ch = (pc.hostname || "").toLowerCase();
            let th = (pt.hostname || "").toLowerCase();
            if (ch.startsWith("www.")) ch = ch.slice(4);
            if (th.startsWith("www.")) th = th.slice(4);
            if (!ch || ch !== th) return false;
            let cpath = pc.pathname || "/";
            let tpath = pt.pathname || "/";
            if (cpath !== "/" && cpath.endsWith("/")) cpath = cpath.slice(0, -1);
            if (tpath !== "/" && tpath.endsWith("/")) tpath = tpath.slice(0, -1);
            const tgtIsHome = (tpath === "/" || tpath === "") && !(pt.search || "").trim();
            const curIsDeeper =
              (cpath !== "/" && cpath !== "") || Boolean((pc.search || "").trim());
            return Boolean(tgtIsHome && curIsDeeper);
          } catch {
            return false;
          }
        })();
        if (skipRewind) {
          driven = true; // treat as already on the live page
          setBrowserOpenRequest({
            url: cur || clean,
            nonce: Date.now(),
            alreadyDriven: true,
          });
          revealWorkbenchBrowser();
          return;
        }
        await desktop.browser.navigate(clean);
        driven = true;
      } catch {
        /* BrowserPanel / CDP attach will retry */
      }
    }
    setBrowserOpenRequest({
      url: clean,
      nonce: Date.now(),
      alreadyDriven: driven,
    });
    if (clean && clean !== "about:blank") browserLiveUrlRef.current = clean;
    // Always mark the activity browser panel so a social modal / sidebar mount
    // shows the live BrowserView (navigate alone leaves it at 1x1 / hidden).
    revealWorkbenchBrowser();
  };

  return { closeBrowserSandbox, openBrowserSandbox, isPublicHttpUrl };
}
