import { ArrowRight, Landmark, Star } from "lucide-react";
import { Title, Brand, Alert, PasswordInput, Hidden } from "../components/ui";
export { getServerSideProps } from "../lib/server";
export default function Login({
  error,
  next,
  email,
  local,
}: {
  error?: string;
  next: string;
  email?: string;
  local?: boolean;
}) {
  return (
    <>
      <Title>Sign in</Title>
      <div className="login-panel">
        <Brand />
        <div className="login-body">
          <div className="kicker">{local ? "Census Review · Local" : "Census Review"}</div>
          <h1>Sign in</h1>
          <p>
            {local
              ? "Use your local workbench account. Passwords are separate from the hosted service and UT sign-in."
              : "Use your project account to access the workbench."}
          </p>
          <Alert>{error}</Alert>
          <form method="post" action="/login" className="stack">
            <Hidden values={{ next }} />
            <label>
              Email address
              <input
                name="email"
                type="email"
                defaultValue={email}
                required
                autoComplete="username"
                placeholder="you@utexas.edu"
                autoFocus
              />
            </label>
            <PasswordInput name="password" label="Password" />
            <button>
              Sign in <ArrowRight />
            </button>
          </form>
          <p className="help">
            <strong>Forgot your password?</strong> Ask an admin for a temporary password on this
            workbench. No reset email is sent.
          </p>
        </div>
        <footer>
          <Landmark size={22} />
          The University of Texas at Austin
        </footer>
      </div>
      <aside className="landscape">
        <div className="plate">
          <div className="star">
            <Star size={18} fill="currentColor" />
          </div>
          <div>United States Census</div>
          <small>1850–1950</small>
        </div>
      </aside>
    </>
  );
}
