import { useEffect, useState } from "react";
import { useSession } from "../components/ui";
import type { Batch, Page, Draft, Snapshot } from "./types";
export type Change = { action: string; value: string | null; reviewer: string; at: string };
type Field = {
  candidate_id: number;
  field_name: string;
  value: string | null;
  ai_value: string | null;
  status: string;
};
export type Claim = {
  tab_id: string;
  token: string;
  submission_id: string;
  lease_key: { page_id: number; run_id: number; line_number: number };
  page_number: number;
  reopened: boolean;
  fields: (Field & {
    raw_value: string | null;
    version: number;
    confidence: string;
    priority: number;
    can_defer: boolean;
    reasons: string[];
  })[];
};
type Common = { batch: Batch; snap: Snapshot; since: string; tab_id: string };
type Row = { page: Page; line_number: number; row_url: string };
export type Edit = Common &
  Row & {
    mode: "form";
    claim: Claim;
    histories: Record<number, Change[]>;
    all_fields: Draft[];
    pageLayout?: {
      version: number;
      fields: Record<string, { position: number; header: string; reading: string | null }>;
    } | null;
    expectsComparison?: boolean;
    other?: { model: string; id: number; agrees: Record<string, boolean> } | null;
  };
export type View = Common & {
  mode: "view";
  page_id: number;
  line_number: number;
  row: {
    page_number: number;
    holder_email: string | null;
    fields: (Field & { history: Change[] })[];
  };
};
type Submission = Common &
  Row & {
    action: string;
    submission: { token?: string; submission_id: string; rationale?: string };
    fields: {
      candidate_id: number;
      field_name: string;
      version: number;
      resolution: string;
      value: string;
    }[];
  };
export type Refusal = Submission &
  (
    | {
        mode: "conflict";
        conflicts: Record<
          number,
          {
            current_version: number;
            theirs_action: string;
            theirs_value: string | null;
            theirs_by: string;
            theirs_at: string;
          }
        >;
      }
    | {
        mode: "busy";
        kind: "save_held" | "moved";
        result: { holder_email?: string; to_run_id?: number };
      }
  );
export type Busy = Common &
  (
    | { mode: "busy"; kind: "all_reserved"; result: { reserved_by: string[] } }
    | (Row & { mode: "busy"; kind: "held" | "own_tab"; result: { holder_email?: string } })
  );
export type Screen =
  | Edit
  | View
  | Refusal
  | Busy
  | (Common &
      (
        { mode: "empty" } | { mode: "shell"; heading: string; claim_fields: Record<string, number> }
      ));

export function useLease(claim: Claim) {
  const { csrf } = useSession();
  const [warning, warn] = useState("");
  useEffect(() => {
    const { page_id, run_id, line_number } = claim.lease_key;
    const controller = new AbortController();
    let lastActive = Date.now(),
      lastRenewal = lastActive,
      renewing = false,
      lost = false;
    async function renew() {
      if (renewing || lost) return;
      renewing = true;
      try {
        const response = await fetch("/review/leases/renew", {
          method: "POST",
          signal: controller.signal,
          headers: { "X-CSRF-Token": csrf },
          body: new URLSearchParams({
            tab_id: claim.tab_id,
            token: claim.token,
            page_id: String(page_id),
            run_id: String(run_id),
            line: String(line_number),
          }),
        });
        if (response.status === 401) {
          location.assign("/login");
          return;
        }
        if (!response.ok) return;
        const result = await response.json();
        if (result.ok) {
          lastRenewal = Date.now();
          warn("");
        } else {
          lost = true;
          warn(
            "Your reservation lapsed. " +
              (result.holder ? result.holder + " has this row now. " : "") +
              "Your values are still here. Saving will check for changes.",
          );
        }
      } catch {
        /* Retry on the next tick after a connectivity interruption. */
      } finally {
        renewing = false;
      }
    }
    const activity = () => {
      const now = Date.now();
      if (now - lastActive > 30000) void renew();
      lastActive = now;
    };
    const events = ["input", "keydown", "pointerdown", "focusin"];
    events.forEach((e) => document.addEventListener(e, activity));
    const timer = setInterval(() => {
      if (lost) return;
      if (Date.now() - lastActive < 120000) void renew();
      else if (Date.now() - lastRenewal > 80000)
        warn("Your reservation expires soon. Type or click to keep it.");
    }, 30000);
    return () => {
      clearInterval(timer);
      controller.abort();
      events.forEach((e) => document.removeEventListener(e, activity));
    };
  }, [claim, csrf]);
  return warning;
}
