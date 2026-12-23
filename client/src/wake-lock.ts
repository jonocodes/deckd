import { useEffect, useRef } from "react";

/** Browsers release the lock when the tab hides, so it is re-acquired on
 * visibility. Failures are logged and swallowed: the screen may just sleep. */
export function useWakeLock(enabled: boolean): void {
  const sentinelRef = useRef<WakeLockSentinel | null>(null);

  useEffect(() => {
    if (!enabled) {
      dropSentinel();
      return;
    }
    if (typeof navigator === "undefined" || !navigator.wakeLock) {
      // Older Android WebView, or a non-secure context.
      console.info("[wake lock] navigator.wakeLock unavailable; screen may sleep");
      return;
    }

    let cancelled = false;

    const acquire = async () => {
      if (cancelled) return;
      if (document.hidden) return; // The request rejects while hidden.
      if (sentinelRef.current) return;
      try {
        const sentinel = await navigator.wakeLock.request("screen");
        if (cancelled) {
          void sentinel.release().catch(() => {});
          return;
        }
        sentinelRef.current = sentinel;
        // The browser can drop the lock itself (screen off, OS pressure);
        // forget it so the next visibility change re-acquires.
        sentinel.addEventListener("release", () => {
          if (sentinelRef.current === sentinel) sentinelRef.current = null;
        });
      } catch (err) {
        console.warn("[wake lock] acquire failed:", err);
      }
    };

    const onVisibility = () => {
      if (document.hidden) {
        // Browsers release on hidden anyway; this covers non-conforming ones.
        dropSentinel();
      } else {
        void acquire();
      }
    };

    document.addEventListener("visibilitychange", onVisibility);
    void acquire();

    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVisibility);
      dropSentinel();
    };

    function dropSentinel() {
      const s = sentinelRef.current;
      if (!s) return;
      sentinelRef.current = null;
      void s.release().catch(() => {});
    }
  }, [enabled]);
}
