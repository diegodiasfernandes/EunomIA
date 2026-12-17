export type RecordStatus = "pending" | "detected" | "confirmed" | "cancelled" | "rejected" | "done" | "expired" | "dismissed";

export type RecordSource = "email" | "manual" | (string & {});

export interface MeetingConflict {
    id: string;
    title: string;
    certainty: "confirmed" | "possible";
    overlap_minutes: number | null;
    status: string;
}

export interface Meeting {
    id: string;
    title: string;
    description: string;
    starts_at: string;
    ends_at: string | null;
    duration_minutes: number | null;
    status: RecordStatus;
    source: RecordSource;
    location: string | null;
    sender: string;
    inbox_email: string;
    pending_action: "update" | "cancel" | null;
    previous_status: RecordStatus | null;
    link: string | null;
    participants: string[];
    calendar_synced: boolean;
    all_day?: boolean;
    possible_duplicate?: boolean;
    review_only?: boolean;
    duplicate_candidates?: { title: string; starts_at: string; ends_at: string; url?: string | null }[];
    inferred_fields: string[];
    attendees?: string[];
    participant_candidates?: ParticipantCandidate[];
    calendar_account?: string;
    created_from_chat?: boolean;
    has_origin?: boolean;
    conflict: boolean;
    conflicts_with: MeetingConflict[];
}

export interface Task {
    id: string;
    title: string;
    description: string;
    responsible: string | null;
    due_at: string | null;
    deadline_reference: string | null;
    inferred_fields: string[];
    sender: string;
    inbox_email: string;
    status: RecordStatus;
    source: RecordSource;
    pending_action: "update" | "cancel" | null;
    previous_status: RecordStatus | null;
    has_origin?: boolean;
}

export interface TaskHistory extends Task {
    google_tasks_synced: boolean;
}

export interface GoogleStatus {
    connected: boolean;
    email: string | null;
    calendar_connected: boolean;
    tasks_connected: boolean;
    agenda_connected?: boolean;
    name?: string | null;
    connection_id?: string;
    accounts?: {
        email: string;
        name: string | null;
        connection_id: string;
        calendar_connected: boolean;
        agenda_connected: boolean;
        tasks_connected: boolean;
    }[];
}

export interface CalendarEvent {
    id: string;
    google_event_id: string;
    local_id: string | null;
    origin: "google" | "eunomia";
    has_origin?: boolean;
    title: string;
    description: string;
    starts_at: string;
    ends_at: string;
    all_day: boolean;
    duration_minutes: number;
    location: string;
    calendar_id: string;
    calendar_name: string;
    time_zone: string;
    url: string | null;
    account_email: string;
    accounts?: string[];
    calendar_copies: {
        account_email: string;
        calendar_id: string;
        google_event_id: string;
    }[];
}

export interface AgendaPage {
    events: CalendarEvent[];
    from_date: string;
    next_from: string;
    warnings: string[];
}

export interface Dashboard {
    tasks: Task[];
    google: GoogleStatus;
}

export type ApprovalItem =
    | { kind: "meeting"; record: Meeting }
    | { kind: "deadline"; record: Task };

export interface ParticipantCandidate {
    email: string;
    name: string;
    role: "participant" | "cc" | "mentioned";
    suggested: boolean;
    reason: string;
}

export interface ChatEventRef {
    ref: string;
    title: string;
    starts_at: string;
    ends_at?: string;
    status: string;
    source: "eunomia" | "google";
    all_day?: boolean;
    url?: string | null;
}

export type ChatAction =
    | null
    | "record_confirmation_required"
    | "record_added"
    | "record_updated"
    | "change_staged"
    | "agenda"
    | "cancel_confirmation_required"
    | "note";

export interface ChatResponse {
    session_id: string;
    new_session?: boolean;
    reply: string;
    action: ChatAction;
    record_type?: "meeting" | "deadline";
    record?: Meeting | Task;
    events?: ChatEventRef[];
}

export interface ChatHistory {
    session_id: string;
    new_session: boolean;
    messages: {
        role: "user" | "assistant";
        text: string;
        payload: Partial<ChatResponse>;
        created_at: string;
    }[];
}

export interface ChatSessionSummary {
    id: string;
    title: string;
    updated_at: string;
}

export interface TimelineEntry {
    message_id: string;
    author: string;
    action: "proposal" | "counterproposal" | "confirmation" | "reschedule" | "cancellation" | "information";
    summary: string;
    received_at: string | null;
    subject?: string;
}

export interface RecordOrigin {
    record_type: "meeting" | "deadline";
    gmail_url: string | null;
    mailbox: string;
    timeline: TimelineEntry[];
    timeline_source: "ai" | "messages";
    messages: { sender: string; received_at: string; subject: string; snippet: string }[];
    attachments: {
        filename: string;
        mime_type: string;
        size: number;
        analysis: "analyzed" | "unsupported" | "too_large" | "unreadable" | "skipped_limit" | null;
        received_at: string;
        sender: string;
        url: string | null;
    }[];
    drive_links: string[];
}

export interface ReconcileResult {
    checked: number;
    updated: number;
    cancelled: number;
    errors: number;
}

export interface SyncRange {
    email_since: string;
    email_until: string;
}

export interface SyncResult {
    emails: number;
    threads?: number;
    accounts_scanned?: number;
    diagnostics?: { scan_id: string; counts: Record<string, number> };
    email_threads_with_events: number;
    pending_items: number;
    new_email_meetings?: number;
}

export interface MeetingPatch {
    title: string;
    description: string;
    starts_at: string;
    ends_at: string;
    location: string;
}

export interface TaskPatch {
    title: string;
    description: string;
    due_at: string | null;
    responsible: string | null;
    deadline_reference: string | null;
}
