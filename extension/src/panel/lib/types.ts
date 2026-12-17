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
    /** Adiada até esta data: some das aprovações sem mudar o horário. */
    snoozed_until?: string | null;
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
    snoozed_until?: string | null;
    event_id?: string | null;
    estimate_minutes?: number | null;
}

export interface TaskHistory extends Task {
    google_tasks_synced: boolean;
    /** Conta Google em que a tarefa foi criada; vazia em tarefas anteriores ainda não identificadas. */
    provider_account?: string;
    /** Tarefa antiga cuja conta Google ainda não foi identificada; seu estado no Google não é verificado. */
    google_link_unverified?: boolean;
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
    kind?: "meeting" | "task";
    no_date?: boolean;
    all_day?: boolean;
    url?: string | null;
}

export interface SlotConflict {
    title: string;
    starts_at: string;
    ends_at: string;
    certainty: "confirmed" | "possible";
    reason?: string;
    origin?: "eunomia" | "google";
    account_email?: string;
}

export type ChatAction =
    | null
    | "record_confirmation_required"
    | "record_added"
    | "record_updated"
    | "change_staged"
    | "agenda"
    | "cancel_confirmation_required"
    | "note"
    | "followups"
    | "followup_draft"
    | "email_answer"
    | "briefing"
    | "plan"
    | "reminder_created"
    | "snoozed";

export interface ChatResponse {
    session_id: string;
    new_session?: boolean;
    reply: string;
    action: ChatAction;
    record_type?: "meeting" | "deadline";
    record?: Meeting | Task;
    events?: ChatEventRef[];
    conflicts?: SlotConflict[];
    availability_verified?: boolean;
    followups?: Followup[];
    draft?: FollowupDraft;
    sources?: EmailSource[];
    queued_requests?: string[];
    plan?: TaskPlan;
    reminder?: Reminder;
    event_id?: string;
}

/** Pedido feito pelo usuário a outra pessoa e que ainda depende dela. */
export interface Followup {
    id: string;
    title: string;
    assignee_name: string;
    assignee_email: string;
    status: "open" | "acknowledged" | "resolved" | "resolved_by_user" | "dismissed";
    last_update: string;
    requested_at: string | null;
    due_at: string | null;
    waiting_days: number | null;
    overdue: boolean;
    snoozed: boolean;
    snoozed_until: string | null;
    gmail_url: string | null;
    mailbox: string;
}

export interface FollowupDraft {
    id: string;
    to: string;
    subject: string;
    body: string;
    facts: string[];
    generated_by: "model" | "template";
    gmail_compose_url: string;
}

export interface EmailSource {
    id: string;
    subject: string;
    sender: string;
    received_at: string;
    account: string;
    gmail_url: string;
}

export interface Reminder {
    id: string;
    title: string;
    rule: "once" | "daily" | "weekdays" | "weekly" | "monthly";
    rule_label: string;
    at_time: string;
    next_at: string;
    due: boolean;
    snoozed: boolean;
    snoozed_until: string | null;
}

export interface PlanEntry {
    task_id: string;
    title: string;
    due_at: string | null;
    estimate_minutes: number;
    status: string;
    slot_start: string | null;
    slot_end: string | null;
    result: "scheduled" | "no_due" | "overdue" | "no_slot" | "after_horizon";
}

export interface TaskPlan {
    plan: PlanEntry[];
    verified: boolean;
    warning: string;
    days: number;
}

export interface Briefing {
    id: string;
    title: string;
    starts_at: string;
    ends_at: string;
    description: string;
    attendees: string[];
    timeline: TimelineEntry[];
    attachments: { filename: string }[];
    drive_links: string[];
    gmail_url: string | null;
    preparation: { id: string; title: string; due_at: string | null; status: string }[];
    preparation_open: number;
    followups: Followup[];
    recent_emails: { subject: string; sender: string; received_at: string }[];
    conflicts: SlotConflict[];
    summary: string | null;
}

export interface SnoozeOption {
    label: string;
    until: string;
}

export type SnoozeKind = "meeting" | "deadline" | "followup" | "reminder";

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
        analysis: "analyzed" | "analyzed_partial" | "unsupported" | "too_large" | "unreadable" | "skipped_limit" | "embedded_image" | null;
        /** Mensagem do anexo, usada para pedir a análise de um anexo que a varredura não leu. */
        message_id?: string;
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
    tasks?: { completed?: number; reopened?: number; deleted?: number; updated?: number; errors?: number };
}

export interface SyncRange {
    email_since?: string;
    email_until?: string;
    last_hours?: number;
    /** Desde a última varredura concluída de cada conta. */
    incremental?: boolean;
}

export interface SyncResult {
    emails: number;
    threads?: number;
    accounts_scanned?: number;
    /** Contas que não puderam ser lidas nesta varredura; as demais foram processadas normalmente. */
    account_errors?: { account_email: string; message: string }[];
    diagnostics?: { scan_id: string; counts: Record<string, number> };
    email_threads_with_events: number;
    pending_items: number;
    range?: { since: string; until: string; last_hours: number | null };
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
