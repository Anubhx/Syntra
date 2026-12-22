import { UserButton, useAuth, useClerk } from "@clerk/react";
import * as Dialog from "@radix-ui/react-dialog";
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createApi, getHealth } from "./api/client";
import type { Mode } from "./api/types";
import { RunList } from "./components/RunList";
import { Button, Icon, Logo, Notice, Skeleton } from "./components/ui";
import { usePoll } from "./hooks/usePoll";
import { go, useRoute } from "./lib/router";
import { Landing } from "./pages/Landing";
import { NewRun } from "./pages/NewRun";
import { RunPage } from "./pages/RunPage";

const WorkflowPage = lazy(() => import("./pages/WorkflowPage"));
const GOAL_KEY = "syntra:pending-goal";

function HealthNotice() {
  const { data } = usePoll("health", getHealth, () => 20_000);
  if (!data || data.status === "ok") return null;
  return (
    <Notice tone={data.status === "blocked" ? "bad" : "hold"} title={data.status === "blocked" ? "Syntra is unavailable right now" : "Running at reduced capacity"}>
      {data.message ?? (data.status === "blocked" ? "New runs won't start until capacity returns." : "Runs may be slower than usual.")}
    </Notice>
  );
}

/** Says plainly when answers are simulated or runs won't be kept. */
function ModeNotice({ mode }: { mode: Mode | null }) {
  if (!mode) return null;
  const demo = mode.ai === "demo";
  const temporary = mode.storage === "memory";
  if (!demo && !temporary) return null; // missing services are covered by HealthNotice
  return (
    <Notice tone="hold" title={demo ? "Demo mode: answers are simulated" : "Runs are not being saved"}>
      {demo && "No Gemini key is set up, so new runs use fixed sample answers. "}
      {temporary && "There is no database, so runs disappear when the server restarts."}
    </Notice>
  );
}

export default function App() {
  const { isLoaded, isSignedIn, getToken, userId } = useAuth();
  const { openSignIn, openSignUp } = useClerk();
  const route = useRoute();
  const tokenRef = useRef(getToken);
  tokenRef.current = getToken;
  const api = useMemo(() => createApi(() => tokenRef.current()), []);

  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [prefill, setPrefill] = useState("");

  const runs = usePoll(isSignedIn ? `runs:${userId}` : null, api.listRuns, (list) =>
    list?.some((r) => r.status === "running" || r.status === "pending") ? 3000 : 12_000
  );
  const reloadRuns = runs.reload;
  const mode = usePoll(isSignedIn ? `mode:${userId}` : null, api.getMode, () => 60_000);
  const workflows = usePoll(isSignedIn ? `workflows:${userId}` : null, api.listWorkflows, () => 60_000);

  const start = useCallback(
    async (goal: string, workflowId?: string) => {
      setStarting(true);
      setStartError(null);
      try {
        const { run_id } = await api.startRun(goal, workflowId);
        reloadRuns();
        go(`#/runs/${run_id}`);
      } catch (e) {
        setStartError((e as Error).message);
      } finally {
        setStarting(false);
      }
    },
    [api, reloadRuns]
  );

  // A goal typed while signed out runs once sign-in completes (survives a redirect).
  useEffect(() => {
    if (!isSignedIn) return;
    const goal = sessionStorage.getItem(GOAL_KEY);
    if (!goal) return;
    sessionStorage.removeItem(GOAL_KEY);
    start(goal);
  }, [isSignedIn, start]);

  const path = route.page === "run" ? `run:${route.runId}` : route.page;
  const lastPath = useRef(path);
  useEffect(() => {
    document.title = !isSignedIn
      ? "Syntra · Intelligence in motion. Humans in control."
      : { home: "New run · Syntra", workflow: "Workflow · Syntra", run: "Run · Syntra" }[route.page];
    if (lastPath.current === path) return;
    lastPath.current = path;
    if (route.page !== "home") setPrefill("");
    setMenuOpen(false);
    document.documentElement.scrollTop = 0;
    // After the drawer has handed focus back, move it to the new screen.
    const timer = window.setTimeout(() => document.getElementById("main")?.focus({ preventScroll: true }), 0);
    return () => window.clearTimeout(timer);
  }, [path, route.page, isSignedIn]);

  const reuse = useCallback((goal: string) => {
    setPrefill(goal);
    go("#/");
  }, []);

  if (!isLoaded) {
    return <div className="boot"><Skeleton lines={3} label="Loading Syntra" /></div>;
  }

  if (!isSignedIn) {
    return (
      <div className="public">
        <button type="button" className="skip btn" onClick={() => document.getElementById("main")?.focus()}>Skip to content</button>
        <header className="topbar">
          <Logo />
          <nav aria-label="On this page">
            {[["how", "How it works"], ["control", "Human control"], ["transparency", "Transparency"]].map(([id, text]) => (
              <a key={id} href={`#${id}`}>{text}</a>
            ))}
          </nav>
          <div>
            <Button variant="quiet" onClick={() => openSignIn()}>Sign in</Button>
            <Button onClick={() => openSignUp()}>Create account</Button>
          </div>
        </header>
        <main id="main" tabIndex={-1}>
          <HealthNotice />
          <Landing
            onSignUp={() => openSignUp()}
            initialGoal={sessionStorage.getItem(GOAL_KEY) ?? ""}
            onSubmit={(goal) => {
              sessionStorage.setItem(GOAL_KEY, goal);
              openSignIn();
            }}
          />
        </main>
      </div>
    );
  }

  const selected = route.page === "run" ? route.runId : undefined;
  const sidebar = (
    <>
      <a className="btn btn-primary" href="#/"><Icon name="plus" size={14} /> New run</a>
      <div className="sidebar-runs">
        <RunList runs={runs.data} loading={runs.loading} selected={selected} />
      </div>
      {runs.error && <Notice tone="hold" title="Can't refresh runs" action={<Button onClick={runs.reload}>Retry</Button>} />}
      <a className="sidebar-link" href="#/workflow" aria-current={route.page === "workflow" ? "page" : undefined}>
        <Icon name="flow" /> Workflow
      </a>
    </>
  );
  const waiting = runs.data?.filter((r) => r.status === "awaiting_hitl").length ?? 0;

  return (
    <div className="shell">
      <button type="button" className="skip btn" onClick={() => document.getElementById("main")?.focus()}>Skip to content</button>
      <header className="topbar">
        <Dialog.Root open={menuOpen} onOpenChange={setMenuOpen}>
          <Dialog.Trigger asChild>
            <Button variant="quiet" className="menu-button" aria-label={waiting ? `Open runs, ${waiting} waiting for you` : "Open runs"}>
              <Icon name="menu" size={18} />
              {waiting > 0 && <span className="badge">{waiting}</span>}
            </Button>
          </Dialog.Trigger>
          <Dialog.Portal>
            <Dialog.Overlay className="overlay" />
            <Dialog.Content className="drawer" aria-describedby={undefined} onClick={(e) => (e.target as HTMLElement).closest("a") && setMenuOpen(false)}>
              <Dialog.Title className="sr-only">Runs and navigation</Dialog.Title>
              <Dialog.Close asChild><Button variant="quiet" className="drawer-close" aria-label="Close menu"><Icon name="close" /></Button></Dialog.Close>
              {sidebar}
            </Dialog.Content>
          </Dialog.Portal>
        </Dialog.Root>
        <a href="#/" className="home-link" aria-label="Syntra home"><Logo /></a>
        <UserButton />
      </header>

      <aside className="sidebar">{sidebar}</aside>

      <main id="main" tabIndex={-1}>
        <HealthNotice />
        <ModeNotice mode={mode.data} />
        {route.page === "run" && <RunPage key={route.runId} api={api} runId={route.runId} userId={userId} onChanged={reloadRuns} onReuse={reuse} />}
        {route.page === "home" && <NewRun busy={starting} error={startError} initialGoal={prefill} onSubmit={start} workflows={workflows.data ?? []} waiting={runs.data?.filter((r) => r.status === "awaiting_hitl") ?? []} />}
        {route.page === "workflow" && (
          <Suspense fallback={<div className="page"><Skeleton label="Loading workflow" /></div>}>
            <WorkflowPage api={api} userId={userId ?? ""} onAccessChanged={workflows.reload} />
          </Suspense>
        )}
      </main>
    </div>
  );
}
