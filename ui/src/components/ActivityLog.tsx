import * as Dialog from "@radix-ui/react-dialog";
import * as Tabs from "@radix-ui/react-tabs";
import { useRef, useState } from "react";
import type { RunEvent } from "../api/types";
import { eventLabel, formatTime, plainMessage } from "../lib/format";
import { Button, Empty } from "./ui";

export function ActivityLog({ events, runId }: { events: RunEvent[]; runId: string }) {
  const [selected, setSelected] = useState<RunEvent | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const transcript = events.map((e) => `[${String(e.seq).padStart(2, "0")}] ${e.event_type} (${e.agent ?? "system"})  ${plainMessage(e.message)}`).join("\n");

  return (
    <section className="panel log" aria-labelledby="log-title">
      <h2 id="log-title">Activity <span className="count">{events.length}</span></h2>
      {events.length === 0 ? (
        <Empty title="Nothing recorded yet">Each handoff, search and decision will appear here.</Empty>
      ) : (
        <Tabs.Root defaultValue="timeline">
          <Tabs.List className="tabs" aria-label="Activity view">
            <Tabs.Trigger value="timeline">Timeline</Tabs.Trigger>
            <Tabs.Trigger value="transcript">Transcript</Tabs.Trigger>
          </Tabs.List>
          <Tabs.Content value="timeline">
            <ol className="events">
              {events.map((e) => (
                <li key={e.event_id}>
                  <button type="button" aria-haspopup="dialog" onClick={(ev) => { opener.current = ev.currentTarget; setSelected(e); }}>
                    <time dateTime={e.timestamp}>{formatTime(e.timestamp)}</time>
                    <span className="event-kind">{eventLabel(e.event_type)}</span>
                    <span className="event-msg">{plainMessage(e.message)}</span>
                  </button>
                </li>
              ))}
            </ol>
          </Tabs.Content>
          <Tabs.Content value="transcript">
            <pre aria-label="Run transcript" tabIndex={0}>{transcript}</pre>
          </Tabs.Content>
        </Tabs.Root>
      )}

      <p className="hint">Run ID <code>{runId}</code></p>

      <Dialog.Root open={selected !== null} onOpenChange={(o) => !o && setSelected(null)}>
        <Dialog.Portal>
          <Dialog.Overlay className="overlay" />
          <Dialog.Content className="dialog" onCloseAutoFocus={(ev) => { ev.preventDefault(); opener.current?.focus(); }}>
            <Dialog.Title>{selected && eventLabel(selected.event_type)}</Dialog.Title>
            <Dialog.Description className="hint">
              Step {selected?.seq}, {selected?.agent ?? "system"}. {plainMessage(selected?.message ?? "")}
            </Dialog.Description>
            <pre tabIndex={0}>{JSON.stringify(selected?.data, null, 2)}</pre>
            <Dialog.Close asChild><Button>Close</Button></Dialog.Close>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </section>
  );
}
