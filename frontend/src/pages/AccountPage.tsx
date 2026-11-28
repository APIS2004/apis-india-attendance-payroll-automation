import { useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { BrandMark } from "../components/Brand";
import { Card, Notice, PageHeader } from "../components/ui";
import { useToast } from "../components/feedback";

/** Change own password. `forced`: shown full-screen after the bootstrap sign-in or an administrator's reset. */
function ChangePasswordForm({ forced }: { forced: boolean }) {
  const { changePassword, me } = useAuth();
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (next !== repeat) {
      setError("The two new passwords are not the same.");
      return;
    }
    setBusy(true);
    try {
      await changePassword(current, next);
      toast("Password changed. Other sessions were signed out.", "ok");
      setCurrent("");
      setNext("");
      setRepeat("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unable to reach the server.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="form-grid narrow" onSubmit={onSubmit} aria-label="Change password">
      {forced && (
        <Notice kind="warn">
          {me?.username === "root"
            ? "This is the first sign-in with the temporary bootstrap account. Choose a new password to continue."
            : "Your password was set by an administrator. Choose a new password to continue."}
        </Notice>
      )}
      {error && <Notice kind="fail">{error}</Notice>}
      <label htmlFor="pw-current">Current password</label>
      <input id="pw-current" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required />
      <label htmlFor="pw-new">New password</label>
      <input id="pw-new" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required />
      <label htmlFor="pw-repeat">Repeat new password</label>
      <input id="pw-repeat" type="password" autoComplete="new-password" value={repeat} onChange={(e) => setRepeat(e.target.value)} required />
      <p className="field-hint">At least 12 characters with three of: lower case, upper case, digit, symbol. Not your user ID.</p>
      <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "Change password"}</button>
    </form>
  );
}

export function ChangePasswordScreen() {
  const { logout } = useAuth();
  return (
    <div className="splash">
      <div className="splash-card">
        <BrandMark size="lg" />
        <h1>APIS HR Command Centre</h1>
        <p className="muted">Set a new password</p>
        <ChangePasswordForm forced />
        <button type="button" className="btn btn-ghost btn-small" onClick={() => void logout()}>Sign out</button>
      </div>
    </div>
  );
}

export function AccountPage() {
  const { me } = useAuth();
  return (
    <>
      <PageHeader title="My account" subtitle={me ? `${me.display_name} · ${me.username}` : undefined} />
      <Card title="Change password">
        <ChangePasswordForm forced={false} />
      </Card>
    </>
  );
}
