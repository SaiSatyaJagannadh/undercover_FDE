import { useEffect, useRef, useState } from "react";
import { cost, getJson } from "./api";
import {
  sendToCopilot,
  storeOpen,
  storedOpen,
  type Conversation,
  type ConversationSummary,
  type CopilotStep,
} from "./copilotApi";
import { Card, ConfirmationCard, Icon } from "./CopilotCard";
import { useHandler } from "./handler";
import { Markdown } from "./Markdown";

const SUGGESTIONS = [
  "Work the queue with 10 agents and tell me what needs me.",
  "What needs me today?",
  "Are we meeting the success criteria we agreed?",
  "Find the customer Maya Patel.",
];
const POLL_MS = 1000;

function Step({
  step,
  now,
  busy,
  onAnswer,
}: Readonly<{
  step: CopilotStep;
  now: number;
  busy: boolean;
  onAnswer: (signOff: boolean) => void;
}>) {
  switch (step.kind) {
    case "message":
      return <div className="bubble mine">{step.text}</div>;
    case "answer":
      return (
        <div className="bubble theirs">
          <Markdown text={step.text} />
          <p className="fine-print">
            {String(step.detail.model_calls ?? 0)} model calls,{" "}
            {cost(step.detail.cost ?? 0)},{" "}
            {(step.detail.seconds ?? 0).toFixed(1)}s
          </p>
        </div>
      );
    case "confirmation":
      return <ConfirmationCard step={step} busy={busy} onAnswer={onAnswer} />;
    case "error":
      return (
        <div className="bubble theirs failed" role="alert">
          {step.text}
        </div>
      );
    default:
      return <Card step={step} now={now} />;
  }
}

/** The conversation the sidebar shows, read once a second while a turn works,
 * and not while it's idle. */
function useConversation(id: string | null) {
  const [found, setFound] = useState<Conversation | null>(null);
  const [now, setNow] = useState(0);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!id) return;
    void getJson<Conversation>(`/api/conversations/${id}`).then(
      (conversation) => {
        setFound(conversation);
        setNow(Date.now());
      },
      () => undefined,
    );
  }, [id, tick]);
  const conversation =
    found && id && found.conversation_id === id ? found : null;
  const working = conversation?.status === "working";
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => {
      setTick((count) => count + 1);
    }, POLL_MS);
    return () => {
      clearInterval(timer);
    };
  }, [working]);
  return {
    conversation,
    now,
    reload: () => {
      setTick((count) => count + 1);
    },
  };
}

function useConversations() {
  const [list, setList] = useState<ConversationSummary[]>([]);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    void getJson<ConversationSummary[]>("/api/conversations").then(
      setList,
      () => undefined,
    );
  }, [tick]);
  return {
    list,
    reload: () => {
      setTick((count) => count + 1);
    },
  };
}

function Status({ conversation }: Readonly<{ conversation: Conversation }>) {
  if (conversation.status === "working")
    return (
      <div className="working-indicator" aria-live="polite">
        <span className="dot" />
        <span className="dot" />
        <span className="dot" />
        <span className="visually-hidden">The Copilot is working</span>
      </div>
    );
  if (conversation.status === "stopped")
    return (
      <p className="muted" role="status">
        This turn stopped. Send a new message to carry on.
      </p>
    );
  return null;
}

function Greeting({
  name,
  busy,
  onAsk,
}: Readonly<{ name: string; busy: boolean; onAsk: (text: string) => void }>) {
  return (
    <div className="greeting">
      <p className="tagline">Hello{name ? `, ${name}` : ""}.</p>
      <p className="muted">Ask about our claims, or ask me to do the work.</p>
      {SUGGESTIONS.map((suggestion) => (
        <button
          key={suggestion}
          type="button"
          className="suggestion"
          disabled={busy}
          onClick={() => {
            onAsk(suggestion);
          }}
        >
          {suggestion}
        </button>
      ))}
    </div>
  );
}

function Composer({
  disabled,
  waiting,
  name,
  onSend,
}: Readonly<{
  disabled: boolean;
  waiting: boolean;
  name: string;
  onSend: (text: string) => Promise<boolean>;
}>) {
  const [draft, setDraft] = useState("");
  const submit = () => {
    void onSend(draft).then((sent) => {
      if (sent) setDraft("");
    });
  };
  return (
    <form
      className="copilot-foot"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <textarea
        aria-label="Ask the Copilot"
        placeholder={
          waiting ? "Please answer the confirmation first" : "Ask the Copilot"
        }
        value={draft}
        rows={2}
        disabled={disabled || waiting}
        onChange={(event) => {
          setDraft(event.target.value);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            submit();
          }
        }}
      />
      <p className="muted signed-in-as">Signed in as {name}</p>
    </form>
  );
}

function Top({
  list,
  id,
  onPick,
  onClose,
}: Readonly<{
  list: ConversationSummary[];
  id: string | null;
  onPick: (id: string | null) => void;
  onClose: () => void;
}>) {
  return (
    <>
      <div className="copilot-top">
        <h2>Copilot</h2>
        <button
          type="button"
          onClick={() => {
            onPick(null);
          }}
        >
          New conversation
        </button>
        <button
          type="button"
          className="collapse"
          aria-label="Collapse the Copilot"
          onClick={onClose}
        >
          ×
        </button>
      </div>
      {list.length > 0 && (
        <select
          aria-label="Earlier conversations"
          value={id ?? ""}
          onChange={(event) => {
            onPick(event.target.value || null);
          }}
        >
          <option value="">Earlier conversations</option>
          {list.map((found) => (
            <option key={found.conversation_id} value={found.conversation_id}>
              {found.title}
            </option>
          ))}
        </select>
      )}
    </>
  );
}

/** The sidebar while open: the conversation, its steps as they happen, and the
 * message box. */
function Sidebar({ onClose }: Readonly<{ onClose: () => void }>) {
  const handler = useHandler();
  const [id, setId] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const conversations = useConversations();
  const { conversation, now, reload } = useConversation(id);
  const end = useRef<HTMLDivElement>(null);
  const steps = conversation?.steps.length ?? 0;
  const status = conversation?.status;

  useEffect(() => {
    const list = end.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [steps, status]);

  const send = async (message: string): Promise<boolean> => {
    const text = message.trim();
    if (!text) return false;
    setSending(true);
    const url = id ? `/api/conversations/${id}/messages` : "/api/conversations";
    const { data, refusal: refused } = await sendToCopilot(url, {
      message: text,
    });
    setSending(false);
    setRefusal(refused);
    const started = (data as { conversation_id?: string }).conversation_id;
    if (!id && started) {
      setId(started);
      conversations.reload();
    }
    reload();
    return refused === null;
  };

  const answer = async (signOff: boolean) => {
    if (!id) return;
    setSending(true);
    const { refusal: refused } = await sendToCopilot(
      `/api/conversations/${id}/confirmation`,
      { sign_off: signOff },
    );
    setSending(false);
    setRefusal(refused);
    reload();
  };

  const busy = sending || status === "working";
  return (
    <aside className="copilot" aria-label="The Copilot">
      <Top
        list={conversations.list}
        id={id}
        onClose={onClose}
        onPick={(picked) => {
          setId(picked);
          setRefusal(null);
        }}
      />
      <div className="copilot-steps" ref={end}>
        {!id && (
          <Greeting
            name={handler?.name.split(" ")[0] ?? ""}
            busy={busy}
            onAsk={(text) => void send(text)}
          />
        )}
        {conversation?.steps.map((step) => (
          <Step
            key={step.step_id}
            step={step}
            now={now}
            busy={sending}
            onAnswer={(signOff) => void answer(signOff)}
          />
        ))}
        {conversation && <Status conversation={conversation} />}
      </div>
      {refusal && (
        <p className="refusal" role="alert">
          {refusal}
        </p>
      )}
      <Composer
        disabled={busy}
        waiting={status === "waiting"}
        name={handler?.name ?? ""}
        onSend={send}
      />
    </aside>
  );
}

/** The UnderCover Copilot, in a sidebar on every signed-in page, or a slim tab
 * when collapsed; the browser remembers which. */
export function Copilot() {
  const [open, setOpen] = useState(storedOpen);
  const toggle = (next: boolean) => {
    storeOpen(next);
    setOpen(next);
  };
  if (!open)
    return (
      <button
        type="button"
        className="copilot-tab"
        aria-label="Open the Copilot"
        onClick={() => {
          toggle(true);
        }}
      >
        <Icon kind="action" />
        <span>Copilot</span>
      </button>
    );
  return (
    <Sidebar
      onClose={() => {
        toggle(false);
      }}
    />
  );
}
