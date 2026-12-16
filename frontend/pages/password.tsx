import { Title, Alert, PasswordInput, Post, useSession } from "../components/ui";
export { getServerSideProps } from "../lib/server";
export default function Password({ done, error }: { done: boolean; error?: string }) {
  const { user } = useSession();
  return (
    <section className="panel narrow">
      <Title>Change password</Title>
      <h1>Change password</h1>
      {done ? (
        <>
          <Alert ok>Password changed. Your other browsers have been signed out.</Alert>
          <a className="button" href="/">
            Back to batches
          </a>
        </>
      ) : (
        <>
          {user.must_change_password && (
            <Alert>
              Enter the temporary password you just used to sign in, then choose a new password.
            </Alert>
          )}
          <Alert>{error}</Alert>
          <Post to="/account/password" className="stack">
            <PasswordInput
              label={user.must_change_password ? "Temporary password" : "Current password"}
              name="current"
              first
            />
            <PasswordInput label="New password (at least 12 characters)" name="new" />
            <PasswordInput label="Confirm new password" name="confirm" />
            <button>Change password</button>
          </Post>
        </>
      )}
    </section>
  );
}
