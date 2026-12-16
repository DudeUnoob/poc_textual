import { UserPlus } from "lucide-react";
import { Title, Alert, Post, Back, useSession, type User } from "../components/ui";
export { getServerSideProps } from "../lib/server";
type Props = {
  users: (User & { id: number; active: boolean })[];
  events: { created_at: string; actor: string; action: string; target: string }[];
  roles: string[];
  temporary?: [string, string];
  notice?: string;
  error?: string;
};
export default function Accounts({ users, events, roles, temporary, notice, error }: Props) {
  const { user } = useSession();
  return (
    <>
      <Title>Accounts</Title>
      <Back />
      <h1>Accounts</h1>
      <p>Every change is recorded. At least one administrator must remain active.</p>
      <Alert>{error}</Alert>
      <Alert ok>{notice}</Alert>
      {temporary && (
        <Alert ok>
          <strong>{"Temporary password for " + temporary[0]}</strong> <code>{temporary[1]}</code>
          <div>
            Shown once. Share it privately with the account holder. No reset email is sent.
            They must change this password when they sign in here.
          </div>
        </Alert>
      )}
      <section className="panel">
        <Post to="/admin/users" className="line add-user">
          <label>
            Email
            <input name="email" type="email" placeholder="someone@utexas.edu" required />
          </label>
          <label>
            Role
            <select name="role">
              {roles.map((r) => (
                <option key={r} value={r}>
                  {r[0].toUpperCase() + r.slice(1)}
                </option>
              ))}
            </select>
          </label>
          <button>
            <UserPlus />
            Add account
          </button>
        </Post>
      </section>
      <section className="panel scroll">
        <table>
          <thead>
            <tr>
              <th>Email</th>
              <th>Role</th>
              <th>Status</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {users.map((u) => {
              const url = "/admin/users/" + u.id + "/",
                admin = u.role === "admin";
              return (
                <tr key={u.id}>
                  <td>
                    {u.email}
                    {user.email === u.email && " (you)"}
                  </td>
                  <td>{u.role}</td>
                  <td>
                    {u.active ? "Active" : "Disabled"}
                    {u.must_change_password && <small>Temporary password</small>}
                  </td>
                  <td>
                    <div className="line compact">
                      <Post
                        to={url + "reset"}
                        confirm={"Issue a new temporary password for " + u.email + "?"}
                      >
                        <button className="secondary">
                          {u.active ? "Reset password" : "Re-enable with new password"}
                        </button>
                      </Post>
                      <Post
                        to={url + (admin ? "demote" : "promote")}
                        confirm={"Change the role of " + u.email + "?"}
                      >
                        <button className="secondary">{admin ? "Make reviewer" : "Make admin"}</button>
                      </Post>
                      {u.active && (
                        <Post
                          to={url + "disable"}
                          confirm={"Disable " + u.email + " and end all their sessions?"}
                        >
                          <button className="plain danger">Disable</button>
                        </Post>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
      <details className="panel">
        <summary>Recent account changes</summary>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th>When (UTC)</th>
                <th>Who</th>
                <th>Action</th>
                <th>Account</th>
              </tr>
            </thead>
            <tbody>
              {events.map((e, i) => (
                <tr key={i}>
                  <td>{e.created_at.slice(0, 16).replace("T", " ")}</td>
                  <td>{e.actor}</td>
                  <td>{e.action.replaceAll("_", " ")}</td>
                  <td>{e.target.slice(5)}</td>
                </tr>
              ))}
              {!events.length && (
                <tr>
                  <td colSpan={4}>No changes recorded yet.</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </details>
    </>
  );
}
