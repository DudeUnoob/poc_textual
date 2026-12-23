export const CENSUS = "U.S. census";
/** What a batch holds: any kind of record, from any year or none. */
export type Described = {
  record_type: string;
  when: string;
  county: string;
  state: string;
  enumeration_district: string;
};
export const kindOf = (b: Described) => [b.record_type, b.when].filter(Boolean).join(" · ");
export const placeOf = (b: Described) =>
  [
    [b.county, b.state].filter(Boolean).join(", "),
    b.enumeration_district &&
      (b.record_type === CENSUS ? "District " : "") + b.enumeration_district,
  ]
    .filter(Boolean)
    .join(" · ");
/** Column names the team already uses, for a kind of record or in a saved template. */
export type Known = { name: string; record: boolean; columns: string[] };

export type Batch = Described & {
  id: number;
  name: string;
  /** False for anything that is not a U.S. census. */
  census: boolean;
  /** The highest line number a page can have. */
  max_line: number;
  source_reference?: string;
  manifest_unlocked: boolean;
  review_run_id: number | null;
};
export type Page = {
  id: number;
  original_filename: string;
  page_number: number | null;
  kind: string;
  metadata_confirmed: boolean;
  import_error: string | null;
  hash: string;
};
export type Brief = { id: number; status: string; completed_pages: number; total_pages: number };
export type Counts = {
  rows_done: number;
  rows_total: number;
  rows_left: number;
  deferred: number;
  run: Brief | null;
  present: string[];
};
export type Activity = { by: string; page_id: number; page: number; line: number };
export type Snapshot = Counts & {
  worker_status?: "online" | "offline" | "stale";
  reserved: Activity[];
  recent_saves: Activity[];
  review_run_id: number | null;
  newer_run_id: number | null;
  queue_count?: number;
  run_cards?: Record<number, ProgressData>;
};
export type Run = {
  id: number;
  model: string;
  label: string;
  status: string;
  comparison: boolean;
  selected_for_review: boolean;
  can_switch: boolean;
};
export type ProgressData = Omit<Brief, "id"> & {
  last_saved_page?: number | null;
  last_saved_at?: string | null;
  uncertain_billing?: boolean;
  message: string;
  percent: number;
  current_page?: number;
  current_filename?: string;
  current_pass?: string;
  api_attempt?: number;
  max_api_attempts: number;
  retry_count: number;
  job_attempt: number;
  review_rows: number;
  last_update?: string;
  step_elapsed_seconds?: number;
  elapsed_seconds?: number;
  possibly_stalled: boolean;
  events: { at: string; message: string; type: string }[];
  error?: string;
  action_required?: string;
  can_resume: boolean;
  terminal: boolean;
};
export type Draft = {
  field_name: string;
  normalized_value: string | null;
  model_confidence: string;
  source_pass: string;
  probability: number | null;
};
