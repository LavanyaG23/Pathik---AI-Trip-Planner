import { Activity } from "lucide-react";
import { useEffect, useState } from "react";
import { type ApiStatus, checkHealth } from "../api";

const LABELS: Record<ApiStatus, string> = {
  checking: "Checking API",
  online: "API online",
  offline: "API offline",
};

export function StatusPill() {
  const [status, setStatus] = useState<ApiStatus>("checking");

  useEffect(() => {
    const controller = new AbortController();
    let timer: number | undefined;
    const poll = async () => {
      const ok = await checkHealth(controller.signal);
      if (controller.signal.aborted) return;
      setStatus(ok ? "online" : "offline");
      timer = window.setTimeout(poll, 15000);
    };
    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, []);

  return (
    <span className={`status-pill status-${status}`} role="status">
      <Activity size={14} aria-hidden />
      {LABELS[status]}
    </span>
  );
}
