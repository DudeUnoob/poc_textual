import { ArrowRight, Landmark, Star } from "lucide-react";
import { Title, Brand, Alert, PasswordInput, Hidden } from "../components/ui";
export { getServerSideProps } from "../lib/server";
export default function Login({
  error,
  next,
  email,
}: {
  error?: string;
  next: string;
  email?: string;
}) {
  return (
    <>
      <Title>Sign in</Title>
      <div className="login-panel">
        <Brand />
        <div className="login-body">
          <div className="kicker">1950 Census Pilot</div>
          <h1>Sign in</h1>
          <p>Use your project account to access the workbench.</p>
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
            <strong>Forgot your password?</strong> Ask a project admin to reset it.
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
          <div>Bastrop County, Texas</div>
          <small>United States Census &nbsp; · &nbsp; 1950</small>
        </div>
      </aside>
    </>
  );
}
