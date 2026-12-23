import type { RefObject } from "react";
import { X } from "lucide-react";
import type { Cell } from "../lib/cells";

/** What the confidence number is, what it is not, and what else gets checked. */
export function Reasons({ second }: { second?: string }) {
  return (
    <ol className="reasons">
      <li>
        <h3>The model rates its own reading</h3>
        <p>
          It is asked how clear the handwriting is (high, medium or low) and how likely it is to be
          right, from 0 to 100%. Nobody has checked that number against the answers, so 90% means
          “it felt sure”. It does not mean 9 in 10 are right.
        </p>
      </li>
      <li>
        <h3>A second model reads the same scan</h3>
        <p>
          {second
            ? second + " read this page without seeing the first model’s answers. "
            : "When a comparison run exists, another model reads the page without seeing the first answers. "}
          A cell where the two differ is marked “models differ”, and is worth your time first.
        </p>
      </li>
      <li>
        <h3>Simple rules catch impossible values</h3>
        <p>
          On a census, an age of 230, or a race or marital status never seen in that year, is marked
          “check”.
        </p>
      </li>
      <li>
        <h3>You decide</h3>
        <p>
          The marks only tell you where to look first. A reading is final when a person saves the
          row. The one exception is a cell marked “accepted”: reviewers had already checked enough
          readings like it and found nearly all of them right.
        </p>
      </li>
    </ol>
  );
}

export function Sureness({
  dialog,
  cell,
  second,
}: {
  dialog: RefObject<HTMLDialogElement | null>;
  cell?: Cell;
  second?: string;
}) {
  return (
    <dialog ref={dialog} aria-labelledby="sure-title">
      <div className="split">
        <h2 id="sure-title">How sure is the model?</h2>
        <button
          type="button"
          className="plain"
          aria-label="Close"
          onClick={() => dialog.current?.close()}
        >
          <X />
        </button>
      </div>
      {cell?.sure && (
        <p className="sure-now">
          {cell.column.label} on this line is rated <b>{cell.sure.word}</b>
          {cell.sure.percent !== undefined && (
            <>
              {" "}
              at <b>{cell.sure.percent}%</b>
            </>
          )}
          .
        </p>
      )}
      <Reasons second={second} />
    </dialog>
  );
}
