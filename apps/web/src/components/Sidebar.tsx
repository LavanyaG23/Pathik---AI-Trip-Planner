import {
  History,
  MapPinned,
  PanelLeft,
  Search,
  Settings,
  SquarePen,
  Trash2,
  UserRound,
} from "lucide-react";
import { useMemo, useState } from "react";
import type { ApiUser } from "../client";
import { type ChatRecord, isEmptyChat } from "../storage";

interface Props {
  open: boolean;
  onToggle: () => void;
  chats: ChatRecord[];
  activeId: string;
  onNew: () => void;
  onOpen: (id: string) => void;
  onDelete: (id: string) => void;
  user: ApiUser | null;
  phase: "connecting" | "ready" | "offline";
  onProfile: () => void;
}

const initials = (name: string) =>
  name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0].toUpperCase())
    .join("") || "?";

const DAY = 24 * 60 * 60 * 1000;

function groupOf(updatedAt: number, now: number): string {
  const startOfToday = new Date(now).setHours(0, 0, 0, 0);
  if (updatedAt >= startOfToday) return "Today";
  if (updatedAt >= startOfToday - DAY) return "Yesterday";
  if (updatedAt >= startOfToday - 7 * DAY) return "Previous 7 days";
  return "Older";
}

export function Sidebar({
  open,
  onToggle,
  chats,
  activeId,
  onNew,
  onOpen,
  onDelete,
  user,
  phase,
  onProfile,
}: Props) {
  const [query, setQuery] = useState("");

  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const now = Date.now();
    const visible = chats
      .filter((c) => !isEmptyChat(c) && c.title.toLowerCase().includes(needle))
      .sort((a, b) => b.updatedAt - a.updatedAt);
    const out: { label: string; items: ChatRecord[] }[] = [];
    for (const chat of visible) {
      const label = groupOf(chat.updatedAt, now);
      const last = out[out.length - 1];
      if (last && last.label === label) last.items.push(chat);
      else out.push({ label, items: [chat] });
    }
    return out;
  }, [chats, query]);

  return (
    <>
      {open && <div className="sidebar-backdrop" onClick={onToggle} aria-hidden />}
      <aside className={`sidebar ${open ? "open" : "closed"}`} aria-label="Chats and account">
        <div className="sb-top">
          <span className="sb-brand">
            <MapPinned size={22} aria-hidden />
            {open && <span>Pathik</span>}
          </span>
          <button
            type="button"
            className="icon-btn"
            onClick={onToggle}
            aria-label={open ? "Collapse sidebar" : "Expand sidebar"}
            aria-expanded={open}
          >
            <PanelLeft size={18} aria-hidden />
          </button>
        </div>

        <button type="button" className="sb-new" onClick={onNew} aria-label="New chat">
          <SquarePen size={16} aria-hidden />
          {open && <span>New chat</span>}
        </button>

        {open ? (
          <>
            <label className="sb-search">
              <Search size={14} aria-hidden />
              <input
                type="search"
                placeholder="Search chats"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label="Search chats"
              />
            </label>
            <nav className="sb-history" aria-label="Chat history">
              {groups.length === 0 && (
                <p className="sb-empty">
                  {query ? "No chats match." : "Your chats will show up here."}
                </p>
              )}
              {groups.map((group) => (
                <section key={group.label}>
                  <h3>{group.label}</h3>
                  <ul>
                    {group.items.map((chat) => (
                      <li key={chat.id} className={chat.id === activeId ? "active" : ""}>
                        <button
                          type="button"
                          className="sb-item"
                          onClick={() => onOpen(chat.id)}
                          aria-current={chat.id === activeId ? "page" : undefined}
                          title={chat.title}
                        >
                          {chat.title}
                        </button>
                        <button
                          type="button"
                          className="sb-del"
                          aria-label={`Delete ${chat.title}`}
                          onClick={() => onDelete(chat.id)}
                        >
                          <Trash2 size={14} aria-hidden />
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </nav>
          </>
        ) : (
          <button
            type="button"
            className="sb-rail"
            onClick={onToggle}
            aria-label="Show chat history"
            title="Chat history"
          >
            <History size={18} aria-hidden />
          </button>
        )}

        <div className="sb-user">
          <button
            type="button"
            className="sb-signin"
            onClick={onProfile}
            disabled={!user}
            aria-label={user ? "Edit profile" : "Not connected"}
          >
            {user ? (
              <span className="avatar-badge" title={user.name}>
                {initials(user.name)}
              </span>
            ) : (
              <span className="avatar-badge guest">
                <UserRound size={16} aria-hidden />
              </span>
            )}
            {open && (
              <span className="sb-user-text">
                <strong>{user ? user.name : phase === "connecting" ? "Connecting…" : "Offline"}</strong>
                <small>
                  {user ? (
                    <>
                      <Settings size={11} aria-hidden />{" "}
                      {user.kind === "guest" ? "Guest · edit" : "Edit profile"}
                    </>
                  ) : phase === "connecting" ? (
                    "Reaching the server"
                  ) : (
                    "Chats are not being saved"
                  )}
                </small>
              </span>
            )}
          </button>
        </div>
      </aside>
    </>
  );
}
