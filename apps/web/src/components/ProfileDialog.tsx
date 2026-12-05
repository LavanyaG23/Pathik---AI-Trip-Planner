import { type FormEvent, useEffect, useRef, useState } from "react";
import type { ApiUser } from "../client";

interface Props {
  user: ApiUser;
  onSave: (name: string) => Promise<void>;
  onDelete: () => Promise<void>;
  onClose: () => void;
}

export function ProfileDialog({ user, onSave, onDelete, onClose }: Props) {
  const [name, setName] = useState(user.name);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const first = useRef<HTMLInputElement>(null);

  useEffect(() => {
    first.current?.select();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const run = async (action: () => Promise<void>) => {
    setPending(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
      setPending(false);
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const clean = name.trim();
    if (clean && clean !== user.name) void run(() => onSave(clean));
    else if (clean) onClose();
  };

  const erase = () => {
    if (
      window.confirm(
        "Delete your account and everything in it (all chats and expenses)? This can't be undone.",
      )
    ) {
      void run(onDelete);
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <form
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="profile-title"
        onSubmit={submit}
      >
        <h2 id="profile-title">Your profile</h2>
        <p className="modal-note">
          You are using a guest account on this device. Your chats, plans and expenses are saved to
          it on the Pathik server; sign-in with an email provider is not available yet.
        </p>
        <label>
          Name
          <input
            ref={first}
            value={name}
            maxLength={120}
            onChange={(e) => setName(e.target.value)}
            autoComplete="name"
            required
          />
        </label>
        {error && (
          <p className="modal-error" role="alert">
            {error}
          </p>
        )}
        <div className="modal-actions">
          <button type="button" className="ghost danger" onClick={erase} disabled={pending}>
            Delete my data
          </button>
          <button type="button" className="ghost" onClick={onClose} disabled={pending}>
            Cancel
          </button>
          <button type="submit" className="cta small" disabled={pending}>
            Save
          </button>
        </div>
      </form>
    </div>
  );
}
