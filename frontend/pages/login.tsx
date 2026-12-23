import type { CSSProperties } from "react";
import { ArrowRight } from "lucide-react";
import { Alert, Hidden, PasswordInput, Title } from "../components/ui";
import { Brand } from "../components/shell";
export { getServerSideProps } from "../lib/server";

// Three handwritten rows. The one in the middle is being read.
const pen = [
  "M26 42c1.8 -7.0 6.8 -10 6.3 -3.5s-3.1 4.0 2.7 3.5c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7c2.0 -7.7 7.5 -11 7.0 -3.8s-3.5 4.4 3.0 3.8c2.0 -6.3 7.5 -9 7.0 -3.1s-3.5 3.6 3.0 3.1M98 42c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c2.0 -6.3 7.5 -9 7.0 -3.1s-3.5 3.6 3.0 3.1M196 42c2.0 -6.3 7.5 -9 7.0 -3.1s-3.5 3.6 3.0 3.1c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7M306 42c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c2.0 -6.3 7.5 -9 7.0 -3.1s-3.5 3.6 3.0 3.1c1.8 -7.0 6.8 -10 6.3 -3.5s-3.1 4.0 2.7 3.5c1.6 -14.0 6.0 -20 5.6 -7.0s-2.8 8.0 2.4 7.0c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7M376 42c2.0 -15.4 7.5 -22 7.0 -7.7s-3.5 8.8 3.0 7.7c1.6 -7.0 6.0 -10 5.6 -3.5s-2.8 4.0 2.4 3.5c2.0 -15.4 7.5 -22 7.0 -7.7s-3.5 8.8 3.0 7.7c1.8 -7.0 6.8 -10 6.3 -3.5s-3.1 4.0 2.7 3.5c2.0 -6.3 7.5 -9 7.0 -3.1s-3.5 3.6 3.0 3.1M478 42c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7c2.0 -14.0 7.5 -20 7.0 -7.0s-3.5 8.0 3.0 7.0",
  "M26 104c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c2.0 -14.0 7.5 -20 7.0 -7.0s-3.5 8.0 3.0 7.0c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c1.6 -7.7 6.0 -11 5.6 -3.8s-2.8 4.4 2.4 3.8c2.0 -7.0 7.5 -10 7.0 -3.5s-3.5 4.0 3.0 3.5c1.6 -7.0 6.0 -10 5.6 -3.5s-2.8 4.0 2.4 3.5M98 104c2.0 -7.7 7.5 -11 7.0 -3.8s-3.5 4.4 3.0 3.8c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7c2.0 -6.3 7.5 -9 7.0 -3.1s-3.5 3.6 3.0 3.1c1.6 -14.0 6.0 -20 5.6 -7.0s-2.8 8.0 2.4 7.0M196 104c1.8 -7.0 6.8 -10 6.3 -3.5s-3.1 4.0 2.7 3.5c1.6 -14.0 6.0 -20 5.6 -7.0s-2.8 8.0 2.4 7.0c2.0 -6.3 7.5 -9 7.0 -3.1s-3.5 3.6 3.0 3.1M306 104c2.0 -7.7 7.5 -11 7.0 -3.8s-3.5 4.4 3.0 3.8c2.0 -7.7 7.5 -11 7.0 -3.8s-3.5 4.4 3.0 3.8c2.0 -14.0 7.5 -20 7.0 -7.0s-3.5 8.0 3.0 7.0c1.6 -14.0 6.0 -20 5.6 -7.0s-2.8 8.0 2.4 7.0c1.8 -6.3 6.8 -9 6.3 -3.1s-3.1 3.6 2.7 3.1M376 104c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c2.0 -7.7 7.5 -11 7.0 -3.8s-3.5 4.4 3.0 3.8c2.0 -15.4 7.5 -22 7.0 -7.7s-3.5 8.8 3.0 7.7c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c2.0 -14.0 7.5 -20 7.0 -7.0s-3.5 8.0 3.0 7.0c1.6 -7.7 6.0 -11 5.6 -3.8s-2.8 4.4 2.4 3.8M478 104c1.6 -7.7 6.0 -11 5.6 -3.8s-2.8 4.4 2.4 3.8c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7c1.6 -14.0 6.0 -20 5.6 -7.0s-2.8 8.0 2.4 7.0c1.8 -7.0 6.8 -10 6.3 -3.5s-3.1 4.0 2.7 3.5",
  "M26 166c1.8 -7.0 6.8 -10 6.3 -3.5s-3.1 4.0 2.7 3.5c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0M98 166c1.6 -7.7 6.0 -11 5.6 -3.8s-2.8 4.4 2.4 3.8c2.0 -14.0 7.5 -20 7.0 -7.0s-3.5 8.0 3.0 7.0c2.0 -7.7 7.5 -11 7.0 -3.8s-3.5 4.4 3.0 3.8c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0c1.6 -14.0 6.0 -20 5.6 -7.0s-2.8 8.0 2.4 7.0c1.6 -7.0 6.0 -10 5.6 -3.5s-2.8 4.0 2.4 3.5M196 166c1.6 -7.0 6.0 -10 5.6 -3.5s-2.8 4.0 2.4 3.5c1.6 -7.0 6.0 -10 5.6 -3.5s-2.8 4.0 2.4 3.5M306 166c1.6 -15.4 6.0 -22 5.6 -7.7s-2.8 8.8 2.4 7.7c1.8 -7.7 6.8 -11 6.3 -3.8s-3.1 4.4 2.7 3.8c1.6 -6.3 6.0 -9 5.6 -3.1s-2.8 3.6 2.4 3.1c2.0 -14.0 7.5 -20 7.0 -7.0s-3.5 8.0 3.0 7.0c2.0 -7.7 7.5 -11 7.0 -3.8s-3.5 4.4 3.0 3.8M376 166c2.0 -7.0 7.5 -10 7.0 -3.5s-3.5 4.0 3.0 3.5c2.0 -15.4 7.5 -22 7.0 -7.7s-3.5 8.8 3.0 7.7c1.8 -6.3 6.8 -9 6.3 -3.1s-3.1 3.6 2.7 3.1c1.8 -15.4 6.8 -22 6.3 -7.7s-3.1 8.8 2.7 7.7c1.8 -14.0 6.8 -20 6.3 -7.0s-3.1 8.0 2.7 7.0M478 166c1.8 -6.3 6.8 -9 6.3 -3.1s-3.1 3.6 2.7 3.1c1.6 -14.0 6.0 -20 5.6 -7.0s-2.8 8.0 2.4 7.0c1.6 -7.0 6.0 -10 5.6 -3.5s-2.8 4.0 2.4 3.5c1.8 -7.0 6.8 -10 6.3 -3.5s-3.1 4.0 2.7 3.5",
];

const example: [heading: string, value: string, from: number, to: number][] = [
  ["Name", "Ellen Hall", 0, 174],
  ["Date", "4 May", 174, 280],
  ["Place", "Mill Creek", 280, 440],
  ["Amount", "12.50", 440, 560],
];

/** What the Workbench does, in one picture. The rule moves along the line once and rests. */
function Showing() {
  return (
    <div className="showing" aria-hidden="true">
      <div>
        <div className="showing-ink">
          <svg viewBox="0 0 560 186">
            <path className="ruled" d="M0 62h560M0 124h560M174 0v186M280 0v186M440 0v186" />
            {pen.map((d, i) => (
              <path key={i} d={d} className={i === 1 ? "pen" : "pen far"} />
            ))}
          </svg>
          <i className="lens" />
        </div>
        <dl>
          {example.map(([heading, value, from, to], i) => (
            <div
              key={heading}
              style={{ width: ((to - from) / 560) * 100 + "%", "--n": i } as CSSProperties}
            >
              <dt>{heading}</dt>
              <dd>
                <span>{value}</span>
              </dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
}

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
          <h1>Sign in</h1>
          <p>
            {local
              ? "Use your account on this computer’s workbench. It is separate from the hosted one and from UT sign-in."
              : "Use your project account."}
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
          <small>
            Forgot your password? Ask an admin for a temporary password. No reset email is sent.
          </small>
        </div>
        <small>The University of Texas at Austin</small>
      </div>
      <Showing />
    </>
  );
}
