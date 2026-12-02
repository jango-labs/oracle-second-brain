export type SourceRef = {
  source_id: string; title?: string | null; locator?: string | null; url?: string | null;
  captured_at?: string | null; confidence?: number | null; view_original?: string | null;
};
export type Evidence = {
  id: string; kind: string; text: string; title: string; scope: string; object_id?: string | null; object_type?: string | null;
  fact_id?: string | null; state?: string | null; confidence?: string | null; effective_from?: string | null; effective_to?: string | null;
  sources: SourceRef[]; score: number; signals: Record<string, unknown>; image?: string | null;
};
export type Confidence = { level: string; weakest?: string | null; basis: string[]; includes_superseded?: string[]; sources?: number };
export type AskEvent =
  | { type: "conversation"; id: string }
  | { type: "agent"; id: string; name: string }
  | { type: "evidence"; evidence: Evidence[]; mode: string; notes?: string[]; diagnostics?: Record<string, unknown> }
  | { type: "token"; text: string }
  | { type: "done"; answer: string; citations: string[]; confidence: Confidence; found: boolean; agent?: string; proposals?: { review_id: number; type: string; title: string }[] }
  | { type: "error"; message: string };
export type Msg = {
  role: "user" | "assistant"; content: string; evidence?: Evidence[]; citations?: string[]; confidence?: Confidence; found?: boolean;
  streaming?: boolean; error?: string; agent?: string; notes?: string[];
};
export type Conversation = { id: string; title: string; updated_at: string; promoted_at?: string | null };
export type ReviewItem = {
  id: number; kind: string; status: string; created_at: string; title: string; summary: string; source_id?: string | null;
  payload: Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
};
export type SourceRow = {
  source_id: string; title: string; source_type: string; processing_state: string; captured_at: string; original_location?: string | null;
  user_context?: string | null; last_error?: string | null; filename?: string | null;
};
export const SCOPES = [
  { id: "brain", label: "Brain" }, { id: "email", label: "Email" }, { id: "photos", label: "Photos" },
  { id: "web", label: "Web" }, { id: "everything", label: "Everything" },
] as const;
