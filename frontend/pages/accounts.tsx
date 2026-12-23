import { ChevronDown, UserPlus } from "lucide-react";
import { Alert, Avatar, Menu, Post, Title, useSession, type User } from "../components/ui";
export { getServerSideProps } from "../lib/server";
type Props = {
  users: (User & { id: number; active: boolean })[];
  events: { created_at: string; actor: string; action: string; target: string }[];
  roles: string[];
  temporary?: [string, string];
  notice?: string;
  error?: string;
};
const title = (role: string) => role[0].toUpperCase() + role.slice(1);

export default function Accounts({ users, events, roles, temporary, notice, error }: Props) {
  const { user } = useSession();
  return (
    <>
      <Title>Accounts</Title>
      <div className="head">
        <div>
          <h1>Accounts</h1>
          <p>Every change is recorded. One administrator always stays active.</p>
        </div>
      </div>
      <Alert>{error}</Alert>
      <Alert ok>{notice}</Alert>
      {temporary && (
        <Alert ok>
          <strong>{"Temporary password for " + temporary[0]}</strong>
          <code>{temporary[1]}</code>
          Shown once. Give it to them privately, because no email is sent. They choose a new
          password when they sign in.
        </Alert>
      )}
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
                {title(r)}
              </option>
            ))}
          </select>
        </label>
        <button>
          <UserPlus />
          Add account
        </button>
      </Post>
      <ul className="people">
        {users.map((u) => {
          const url = "/admin/users/" + u.id + "/",
            admin = u.role === "admin";
          return (
            <li key={u.id} className={u.active ? "" : "off"}>
              <Avatar email={u.email} />
              <div>
                <strong>
                  {u.email}
                  {user.email === u.email && " (you)"}
                </strong>
                <small>
                  {title(u.role)}
                  {!u.active && " · Disabled"}
                  {u.must_change_password && " · Has a temporary password"}
                </small>
              </div>
              <Menu
                label={"Manage " + u.email}
                summary={
                  <>
                    Manage <ChevronDown />
                  </>
                }
              >
                <Post
                  to={url + "reset"}
                  confirm={{
                    title: u.active ? "Reset this password?" : "Enable this account again?",
                    body: u.email + " gets a temporary password, shown to you once.",
                    action: u.active ? "Reset password" : "Enable account",
                    safe: true,
                  }}
                >
                  <button>{u.active ? "Reset password" : "Re-enable with new password"}</button>
                </Post>
                <Post
                  to={url + (admin ? "demote" : "promote")}
                  confirm={{
                    title: admin ? "Make this admin a reviewer?" : "Make this reviewer an admin?",
                    body: admin
                      ? u.email + " can no longer manage accounts or approve releases."
                      : u.email + " will be able to manage accounts and approve releases.",
                    action: admin ? "Make reviewer" : "Make admin",
                    safe: true,
                  }}
                >
                  <button>{admin ? "Make reviewer" : "Make admin"}</button>
                </Post>
                {u.active && (
                  <Post
                    to={url + "disable"}
                    confirm={{
                      title: "Disable this account?",
                      body: u.email + " is signed out everywhere. Their past decisions stay.",
                      action: "Disable account",
                    }}
                  >
                    <button className="danger">Disable</button>
                  </Post>
                )}
              </Menu>
            </li>
          );
        })}
      </ul>
      <details className="fold">
        <summary>Recent account changes</summary>
        {events.length ? (
          <ol className="events">
            {events.map((e, i) => (
              <li key={i}>
                <small>{e.created_at.slice(0, 16).replace("T", " ")} UTC</small> {e.actor}:{" "}
                {e.action.replaceAll("_", " ")}, {e.target.slice(5)}
              </li>
            ))}
          </ol>
        ) : (
          <p>No changes yet.</p>
        )}
      </details>
    </>
  );
}
