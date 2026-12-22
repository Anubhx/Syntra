import { useEffect, useState } from "react";

export type Route = { page: "home" } | { page: "workflow" } | { page: "run"; runId: string };

export function parseRoute(hash: string): Route {
  const run = hash.match(/^#\/runs\/([\w-]+)$/);
  if (run) return { page: "run", runId: run[1] };
  return hash === "#/workflow" ? { page: "workflow" } : { page: "home" };
}

export const go = (path: string) => {
  window.location.hash = path;
};

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
