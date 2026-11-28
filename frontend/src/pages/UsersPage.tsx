import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useAction, useApi } from "../api/useApi";
import { useAuth } from "../auth/AuthContext";
import { useConfirm } from "../components/feedback";
import { ActionMessages, Badge, Card, DataTable, ErrorNotice, Loading, Notice, PageHeader } from "../components/ui";
import { when } from "./CommandCentrePage";

interface User {
  user_id: number; username: string; display_name: string; email: string | null; role: string | null; role_label: string | null;
  is_active: boolean; must_change_password: boolean; locked: boolean; last_login_at: string | null; password_changed_at: string | null;
}
interface UsersResponse { auth_mode: string; roles: { code: string; label: string }[]; min_password_length: number; users: User[] }

function NewUser({ roles, onDone }: { roles: UsersResponse["roles"]; onDone: () => void }) {
  const { busy, error, message, run } = useAction();
  const [form, setForm] = useState({ username: "", display_name: "", email: "", role: "HR", temporary_password: "" });
  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: e.target.value }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    const r = await run(() => api.post<User>("/v1/users", { ...form, email: form.email || null }),
      (u) => `User ${u.username} created; they must change the password at first sign-in.`);
    if (r) {
      setForm({ username: "", display_name: "", email: "", role: "HR", temporary_password: "" });
      onDone();
    }
  }

  return (
    <form className="form-grid" onSubmit={submit} aria-label="Add user">
      <ActionMessages error={error} message={message} />
      <label htmlFor="u-id">User ID</label><input id="u-id" value={form.username} onChange={set("username")} required />
      <label htmlFor="u-name">Name</label><input id="u-name" value={form.display_name} onChange={set("display_name")} required />
      <label htmlFor="u-mail">Email (optional)</label><input id="u-mail" type="email" value={form.email} onChange={set("email")} />
      <label htmlFor="u-role">Role</label>
      <select id="u-role" value={form.role} onChange={set("role")}>{roles.map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}</select>
      <label htmlFor="u-pw">Temporary password</label>
      <input id="u-pw" type="password" autoComplete="new-password" value={form.temporary_password} onChange={set("temporary_password")} required />
      <button type="submit" className="btn btn-primary" disabled={busy}>Add user</button>
    </form>
  );
}

export function UsersPage() {
  const { data, error, loading, reload } = useApi<UsersResponse>("/v1/users");
  const { me } = useAuth();
  const confirm = useConfirm();
  const act = useAction();

  async function change(u: User, body: Partial<User> & { role?: string }, text: string) {
    if (await confirm({ title: text, message: `${u.display_name} (${u.username})`, danger: body.is_active === false })) {
      if (await act.run(() => api.put<User>(`/v1/users/${u.user_id}`, body), "Saved.")) reload();
    }
  }
  const [resetFor, setResetFor] = useState<User | null>(null);
  const [resetPw, setResetPw] = useState("");
  async function reset(e: FormEvent) {
    e.preventDefault();
    if (!resetFor) return;
    if (await act.run(() => api.post<User>(`/v1/users/${resetFor.user_id}/reset-password`, { temporary_password: resetPw }),
      `Password of ${resetFor.username} reset; they must change it at next sign-in.`)) {
      setResetFor(null);
      setResetPw("");
      reload();
    }
  }
  async function revoke(u: User) {
    if (await act.run(() => api.post<User>(`/v1/users/${u.user_id}/revoke-sessions`, {}), "Sessions ended.")) reload();
  }

  return (
    <>
      <PageHeader title="Users" subtitle="The application's authorised users (Administrator, HR Operator, Management / HOD)" />
      {loading && !data && <Loading />}
      {error && <ErrorNotice error={error} />}
      {data && data.auth_mode !== "local" && (
        <Notice kind="warn">This installation runs without sign-in (this PC only). User accounts apply once AUTH_MODE=local is set on the server.</Notice>
      )}
      <ActionMessages error={act.error} message={act.message} />
      {data && (
        <>
          <DataTable rows={data.users} rowKey={(u) => String(u.user_id)} pageSize={0}
            columns={[
              { header: "User ID", render: (u) => u.username },
              { header: "Name", render: (u) => u.display_name },
              { header: "Role", render: (u) => u.role_label ?? "—" },
              { header: "Status", render: (u) => (
                <>{u.is_active ? <Badge kind="ok">active</Badge> : <Badge kind="fail">inactive</Badge>}
                  {u.must_change_password && <Badge kind="warn">must change password</Badge>}{u.locked && <Badge kind="warn">locked</Badge>}</>) },
              { header: "Last sign-in", render: (u) => when(u.last_login_at), value: (u) => u.last_login_at ?? "" },
              { header: "", sortable: false, render: (u) => (
                <span className="row-actions">
                  <select aria-label={`Role of ${u.username}`} value={u.role ?? ""} disabled={act.busy}
                    onChange={(e) => void change(u, { role: e.target.value }, `Change role to ${data.roles.find((r) => r.code === e.target.value)?.label}?`)}>
                    {data.roles.map((r) => <option key={r.code} value={r.code}>{r.label}</option>)}
                  </select>
                  <button type="button" className="btn btn-ghost btn-small" disabled={act.busy || u.user_id === me?.user_id && u.is_active}
                    onClick={() => void change(u, { is_active: !u.is_active }, u.is_active ? "Deactivate this user?" : "Activate this user?")}>
                    {u.is_active ? "Deactivate" : "Activate"}</button>
                  <button type="button" className="btn btn-ghost btn-small" disabled={act.busy} onClick={() => { setResetFor(u); setResetPw(""); }}>Reset password</button>
                  <button type="button" className="btn btn-ghost btn-small" disabled={act.busy} onClick={() => void revoke(u)}>End sessions</button>
                </span>) },
            ]} />
          {resetFor && (
            <Card title={`Reset password: ${resetFor.display_name} (${resetFor.username})`}
              actions={<button type="button" className="btn btn-ghost btn-small" onClick={() => setResetFor(null)}>Cancel</button>}>
              <form className="form-grid narrow" onSubmit={reset} aria-label="Reset password">
                <label htmlFor="r-pw">Temporary password</label>
                <input id="r-pw" type="password" autoComplete="new-password" value={resetPw} onChange={(e) => setResetPw(e.target.value)} required />
                <button type="submit" className="btn btn-primary" disabled={act.busy}>Reset password</button>
              </form>
            </Card>
          )}
          <Card title="Add user"><NewUser roles={data.roles} onDone={reload} /></Card>
          <p className="small muted">Temporary passwords need at least {data.min_password_length} characters with three of: lower case, upper case,
            digit, symbol. Every change is recorded in the audit log.</p>
        </>
      )}
    </>
  );
}
