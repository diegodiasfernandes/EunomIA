import axios, { isAxiosError } from "axios";
import type {
    AgendaPage,
    ChatHistory,
    ChatSessionSummary,
    ChatResponse,
    CalendarEvent,
    ReconcileResult,
    RecordOrigin,
    Dashboard,
    Meeting,
    MeetingPatch,
    RecordStatus,
    SlotConflict,
    SyncRange,
    SyncResult,
    Task,
    TaskHistory,
    TaskPatch,
} from "./types";

export const API_URL = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(
    /\/+$/,
    "",
);

/** Decisão pendente sobre a conta Google de uma tarefa (409 tasks_account_*). */
export interface TaskAccountDetail {
    code: string;
    message: string;
    origin_accounts: string[];
    options: string[];
    origin_connected: string[];
}

export class ApiError extends Error {
    readonly status: number | null;
    readonly offline: boolean;
    readonly code: string | null;
    readonly conflicts: SlotConflict[];
    readonly taskAccount: TaskAccountDetail | null;

    constructor(message: string, status: number | null = null, offline = false, code: string | null = null,
        conflicts: SlotConflict[] = [], taskAccount: TaskAccountDetail | null = null) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.offline = offline;
        this.code = code;
        this.conflicts = conflicts;
        this.taskAccount = taskAccount;
    }
}

function toApiError(error: unknown): ApiError {
    if (!isAxiosError(error)) return new ApiError("Algo inesperado aconteceu. Tente novamente.");
    if (!error.response) {
        if (error.code === "ECONNABORTED") {
            return new ApiError(
                "A API demorou demais para responder. Tente novamente em instantes.",
            );
        }
        return new ApiError(`Não foi possível acessar a API em ${API_URL}.`, null, true);
    }
    const detail: unknown = error.response.data?.detail;
    if (typeof detail === "string") return new ApiError(detail, error.response.status);
    if (detail && typeof detail === "object" && !Array.isArray(detail) && "message" in detail) {
        const structured = detail as { message: unknown; code?: unknown; conflicts?: unknown };
        const code = typeof structured.code === "string" ? structured.code : null;
        const list = (value: unknown) => (Array.isArray(value) ? value.map(String) : []);
        const raw = detail as Record<string, unknown>;
        return new ApiError(
            String(structured.message),
            error.response.status,
            false,
            code,
            Array.isArray(structured.conflicts) ? (structured.conflicts as SlotConflict[]) : [],
            code?.startsWith("tasks_account")
                ? { code, message: String(structured.message), origin_accounts: list(raw.origin_accounts),
                    options: list(raw.options), origin_connected: list(raw.origin_connected) }
                : null,
        );
    }
    if (Array.isArray(detail)) {
        const messages = detail
            .map((item) =>
                item && typeof item === "object" && "msg" in item ? String(item.msg) : "",
            )
            .filter(Boolean);
        if (messages.length) return new ApiError(messages.join(" "), error.response.status);
    }
    return new ApiError("Não foi possível concluir esta ação.", error.response.status);
}

export const http = axios.create({
    baseURL: API_URL,
    timeout: 20_000,
    headers: { "Content-Type": "application/json" },
});

let activeConnection: string | null = null;
http.interceptors.request.use((config) => {
    if (activeConnection !== null) config.headers.set("X-Eunomia-Connection", activeConnection);
    return config;
});

http.interceptors.response.use(
    (response) => response,
    (error: unknown) => Promise.reject(toApiError(error)),
);

const path = (base: string, id: string) => `${base}/${encodeURIComponent(id)}`;

export const api = {
    agenda: (from: string | null) =>
        http.get<AgendaPage>("/api/agenda", { params: from ? { from_date: from } : {}, timeout: 90_000 })
            .then((r) => r.data),
    deleteAgendaEvent: (copies: CalendarEvent["calendar_copies"]) =>
        http.post<{ deleted: number }>("/api/agenda/delete", { copies }).then((r) => r.data),
    dashboard: () => http.get<Dashboard>("/api/dashboard").then((r) => {
        activeConnection = r.data.google.connection_id ?? (r.data.google.connected ? "legacy" : "offline");
        return r.data;
    }),

    disconnectGoogle: (email: string) => http.post<{ connected: false; revoked: boolean }>(
        "/api/integrations/google/disconnect", { expected_email: email, confirmed: true }, { timeout: 30_000 },
    ).then((r) => { activeConnection = "offline"; return r.data; }),

    events: () => http.get<{ events: Meeting[] }>("/api/events").then((r) => r.data.events),

    taskHistory: () =>
        http.get<{ tasks: TaskHistory[] }>("/api/tasks/history").then((r) => r.data.tasks),

    setMeetingStatus: (
        id: string,
        status: Extract<RecordStatus, "pending" | "confirmed" | "cancelled" | "rejected">,
        options: { attendees?: string[]; calendar_account?: string; acknowledge_conflicts?: boolean } = {},
    ) =>
        http
            .patch<{
                id: string;
                status: RecordStatus;
                calendar_synced?: boolean;
                calendar_account?: string;
                invited?: string[];
            }>(path("/api/events", id), { status, ...options }, { timeout: 45_000 })
            .then((r) => r.data),

    origin: (kind: "meeting" | "deadline", id: string) =>
        http
            .get<RecordOrigin>(`${path(kind === "meeting" ? "/api/events" : "/api/tasks", id)}/origin`)
            .then((r) => r.data),

    analyzeAttachment: (messageId: string, filename: string) =>
        http
            .post<{ filename: string; analysis: string | null; pending_items: number }>(
                "/api/attachments/analyze", { message_id: messageId, filename }, { timeout: 0 })
            .then((r) => r.data),

    reconcileCalendar: () =>
        http.post<ReconcileResult>("/api/calendar/reconcile", null, { timeout: 60_000 }).then((r) => r.data),

    setTaskStatus: (
        id: string,
        status: Extract<RecordStatus, "confirmed" | "cancelled" | "rejected" | "done">,
        options?: { target_account?: string; confirm_other_account?: boolean; remember_account?: boolean },
    ) =>
        http
            .patch<{
                id: string;
                status: RecordStatus;
                google_tasks_synced?: boolean;
                account?: string;
                origin_accounts?: string[];
                cross_account?: boolean;
            }>(path("/api/tasks", id), { status, ...options })
            .then((r) => r.data),

    editMeeting: (id: string, patch: MeetingPatch) =>
        http.patch(path("/api/events", id), patch).then((r) => r.data),

    editTask: (id: string, patch: TaskPatch) =>
        http.patch(path("/api/tasks", id), patch).then((r) => r.data),

    addMeeting: (meeting: Meeting) =>
        http.post("/api/events", { ...meeting, created_from_chat: true }).then((r) => r.data),

    addTask: (task: Task) => http.post("/api/tasks", task).then((r) => r.data),

    chat: (message: string, sessionId: string | null) =>
        http
            .post<ChatResponse>("/api/chat", { message, session_id: sessionId }, { timeout: 90_000 })
            .then((r) => r.data),

    chatHistory: (sessionId: string) =>
        http.get<ChatHistory>(path("/api/chat", sessionId)).then((r) => r.data),

    chatSessions: () =>
        http.get<{ sessions: ChatSessionSummary[] }>("/api/chat/sessions").then((r) => r.data.sessions),

    chatNote: (sessionId: string, text: string) =>
        http.post(`${path("/api/chat", sessionId)}/notes`, { text }).then((r) => r.data),

    // Each thread goes through Gemini, so a scan can take minutes.
    syncEmails: (range: SyncRange) =>
        http
            .post<{ result: SyncResult }>("/api/integrations/google/sync", range, { timeout: 0 })
            .then((r) => r.data.result),

    googleAuthUrl: `${API_URL}/api/integrations/google/auth`,
};
