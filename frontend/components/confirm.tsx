import { useEffect, useRef, useState } from "react";

type Question = { title: string; body?: string; action: string; danger?: boolean };
let host: ((question: Question) => Promise<boolean>) | undefined;
let withdraw: (() => void) | undefined;

/** Ask before something that cannot be undone. The button says what it will do. */
export function ask(question: Question): Promise<boolean> {
  return host ? host(question) : Promise.resolve(window.confirm(question.title));
}
/** Close a question that no longer applies. Whoever asked hears no. */
export const unask = () => withdraw?.();

export function Confirm() {
  const dialog = useRef<HTMLDialogElement>(null);
  const answer = useRef<(yes: boolean) => void>(undefined);
  const [question, setQuestion] = useState<Question>();
  useEffect(() => {
    host = (next) => {
      answer.current?.(false);
      setQuestion(next);
      dialog.current?.showModal();
      return new Promise((resolve) => (answer.current = resolve));
    };
    withdraw = () => close(false);
    return () => {
      host = withdraw = undefined;
    };
  }, []);
  const close = (yes: boolean) => {
    answer.current?.(yes);
    answer.current = undefined;
    dialog.current?.close();
  };
  return (
    <dialog
      ref={dialog}
      className="ask"
      role="alertdialog"
      aria-labelledby="ask-title"
      aria-describedby={question?.body ? "ask-body" : undefined}
      // This arrives late, so the next question may already be open.
      onClose={(e) => !e.currentTarget.open && close(false)}
      onClick={(e) => e.target === e.currentTarget && close(false)}
    >
      <h2 id="ask-title">{question?.title}</h2>
      {question?.body && <p id="ask-body">{question.body}</p>}
      <div className="line">
        <button type="button" className="secondary" autoFocus onClick={() => close(false)}>
          Cancel
        </button>
        <button
          type="button"
          className={question?.danger ? "danger solid" : ""}
          onClick={() => close(true)}
        >
          {question?.action}
        </button>
      </div>
    </dialog>
  );
}
