import { Alert, Crumbs, PasswordInput, Post, Title, useSession } from "../components/ui";
export { getServerSideProps } from "../lib/server";
export default function Password({ done, error }: { done: boolean; error?: string }) {
  const { user } = useSession();
  return (
    <section className="slim">
      <Title>Change password</Title>
      {!user.must_change_password && <Crumbs />}
      <h1>{user.must_change_password ? "Choose your own password" : "Change password"}</h1>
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
            <p>
              Enter the temporary password you just signed in with, then a new one only you know.
            </p>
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
