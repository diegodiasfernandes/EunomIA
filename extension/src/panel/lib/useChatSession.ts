import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { useRefresh } from "./queries";
import type {
    ApprovalItem,
    ChatEventRef,
    ChatResponse,
    ChatSessionSummary,
    EmailSource,
    Followup,
    FollowupDraft,
    Meeting,
    Task,
} from "./types";

export type DraftState = "open" | "added" | "dismissed" | "superseded";
export type CancelState = "open" | "done" | "dismissed";

export interface ChatMessage {
    id: string;
    role: "user" | "assistant";
    text: string;
    failed?: boolean;
    draft?: ApprovalItem;
    draftState?: DraftState;
    events?: ChatEventRef[];
    cancel?: ChatEventRef[];
    cancelState?: CancelState;
    /** Registro gravado ou alterado pela conversa, reapresentado com o estado salvo no backend. */
    saved?: ApprovalItem;
    savedLabel?: string;
    followups?: Followup[];
    followupDraft?: FollowupDraft;
    sources?: EmailSource[];
    queued?: string[];
    briefingEventId?: string;
    /** Resposta de planejamento: oferece abrir "Planejar tarefas" para reservar os blocos. */
    plan?: boolean;
}

const SAVED_LABEL: Partial<Record<NonNullable<ChatResponse["action"]>, string>> = {
    record_added: "Enviado para aprovações",
    record_updated: "Atualizado",
    change_staged: "Alteração aguardando aprovação",
};

const STORAGE_KEY = "eunomia.chat.session";

// chrome.storage fica disponível tanto no painel lateral quanto no iframe do Calendar;
// localStorage é o plano B fora da extensão (ex.: `npm run dev` aberto direto no navegador).
const storage = {
    async get(): Promise<string | null> {
        if (typeof chrome !== "undefined" && chrome.storage?.local) {
            const value = await chrome.storage.local.get(STORAGE_KEY);
            return (value[STORAGE_KEY] as string | undefined) ?? null;
        }
        return localStorage.getItem(STORAGE_KEY);
    },
    async set(id: string | null) {
        if (typeof chrome !== "undefined" && chrome.storage?.local) {
            if (id) await chrome.storage.local.set({ [STORAGE_KEY]: id });
            else await chrome.storage.local.remove(STORAGE_KEY);
            return;
        }
        if (id) localStorage.setItem(STORAGE_KEY, id);
        else localStorage.removeItem(STORAGE_KEY);
    },
};

function toMessage(role: "user" | "assistant", text: string, payload: Partial<ChatResponse> = {}): ChatMessage {
    const message: ChatMessage = { id: crypto.randomUUID(), role, text };
    if (payload.action === "record_confirmation_required" && payload.record) {
        message.draft =
            payload.record_type === "deadline"
                ? { kind: "deadline", record: payload.record as Task }
                : { kind: "meeting", record: payload.record as Meeting };
        message.draftState = "open";
    }
    if (payload.action && SAVED_LABEL[payload.action] && payload.record) {
        message.saved =
            payload.record_type === "deadline"
                ? { kind: "deadline", record: payload.record as Task }
                : { kind: "meeting", record: payload.record as Meeting };
        message.savedLabel = SAVED_LABEL[payload.action];
    }
    if (payload.action === "agenda" && payload.events?.length) message.events = payload.events;
    if (payload.action === "cancel_confirmation_required" && payload.events?.length) {
        message.cancel = payload.events;
        message.cancelState = "open";
    }
    if (payload.action === "followups" && payload.followups?.length) message.followups = payload.followups;
    if (payload.action === "followup_draft" && payload.draft) message.followupDraft = payload.draft;
    if (payload.sources?.length) message.sources = payload.sources;
    if (payload.queued_requests?.length) message.queued = payload.queued_requests;
    if (payload.action === "briefing" && payload.event_id) message.briefingEventId = payload.event_id;
    if (payload.action === "plan" && payload.plan?.plan.some((entry) => entry.slot_start)) message.plan = true;
    return message;
}

/** Um rascunho corrigido substitui o cartão anterior do mesmo registro, sem repetir ações. */
function supersede(messages: ChatMessage[]): ChatMessage[] {
    const latest = new Map<string, string>();
    for (const message of messages) {
        if (message.draft && message.draftState === "open") latest.set(message.draft.record.id, message.id);
    }
    let lastCancel: string | undefined;
    for (const message of messages) if (message.cancel && message.cancelState === "open") lastCancel = message.id;
    return messages.map((message) => {
        if (message.draft && message.draftState === "open" && latest.get(message.draft.record.id) !== message.id) {
            return { ...message, draftState: "superseded" };
        }
        if (message.cancel && message.cancelState === "open" && message.id !== lastCancel) {
            return { ...message, cancelState: "dismissed" };
        }
        return message;
    });
}

export function useChatSession(scope: string) {
    const [messages, setMessages] = useState<ChatMessage[]>([]);
    const [sessionId, setSessionId] = useState<string | null>(null);
    const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
    const [restoring, setRestoring] = useState(true);
    const refresh = useRefresh();
    const sessionRef = useRef<string | null>(null);

    useEffect(() => {
        if (scope === "loading") return;
        void api.chatSessions()
            .then(setSessions)
            .catch(() => setSessions([]));
    }, [scope, sessionId]);

    useEffect(() => {
        let active = true;
        if (scope === "loading") {
            setRestoring(true);
            return () => {
                active = false;
            };
        }
        setRestoring(true);
        void (async () => {
            try {
                const stored = await storage.get();
                if (!stored) return;
                const history = await api.chatHistory(stored);
                if (!active) return;
                // Outra conta conectada: o backend abre uma sessão nova e isolada.
                sessionRef.current = history.session_id;
                setSessionId(history.session_id);
                await storage.set(history.session_id);
                const restored = history.messages
                    .filter((item) => item.payload?.action !== "note" || item.text)
                    .map((item) => toMessage(item.role, item.text, item.payload));
                // Só o último cartão continua acionável; os anteriores já foram resolvidos ou
                // substituídos, e o estado real deles está em Agenda/Aprovações.
                const last = restored.length - 1;
                setMessages(
                    supersede(restored).map((message, index) =>
                        index === last
                            ? message
                            : {
                                  ...message,
                                  draftState: message.draft ? "superseded" : undefined,
                                  cancelState: message.cancel ? "dismissed" : undefined,
                              },
                    ),
                );
            } catch {
                // Sem histórico recuperável: a conversa recomeça normalmente.
            } finally {
                if (active) setRestoring(false);
            }
        })();
        return () => {
            active = false;
        };
    }, [scope]);

    const chat = useMutation({
        mutationFn: (message: string) => api.chat(message, sessionRef.current),
    });

    const append = (message: ChatMessage) => setMessages((current) => supersede([...current, message]));

    function send(text: string) {
        append(toMessage("user", text));
        chat.mutate(text, {
            onSuccess: (response) => {
                if (response.session_id !== sessionRef.current) {
                    sessionRef.current = response.session_id;
                    setSessionId(response.session_id);
                    void storage.set(response.session_id);
                }
                append(toMessage("assistant", response.reply, response));
                // EV-10: a interface reflete o que o backend realmente gravou.
                if (response.action && ["record_added", "record_updated", "change_staged"].includes(response.action)) {
                    void refresh();
                }
            },
            onError: (error) => append({ ...toMessage("assistant", error.message), failed: true }),
        });
    }

    async function note(text: string) {
        append(toMessage("assistant", text));
        if (sessionRef.current) await api.chatNote(sessionRef.current, text).catch(() => undefined);
    }

    async function reset() {
        sessionRef.current = null;
        setSessionId(null);
        setMessages([]);
        await storage.set(null);
        await api.chatSessions().then(setSessions).catch(() => undefined);
    }

    async function load(id: string) {
        setRestoring(true);
        try {
            const history = await api.chatHistory(id);
            sessionRef.current = history.session_id;
            setSessionId(history.session_id);
            await storage.set(history.session_id);
            const restored = history.messages
                .filter((item) => item.payload?.action !== "note" || item.text)
                .map((item) => toMessage(item.role, item.text, item.payload));
            const last = restored.length - 1;
            setMessages(
                supersede(restored).map((message, index) =>
                    index === last
                        ? message
                        : {
                              ...message,
                              draftState: message.draft ? "superseded" : undefined,
                              cancelState: message.cancel ? "dismissed" : undefined,
                          },
                ),
            );
        } catch {
            setMessages([]);
        } finally {
            setRestoring(false);
        }
    }

    const setDraftState = (id: string, draftState: DraftState) =>
        setMessages((current) => current.map((message) => (message.id === id ? { ...message, draftState } : message)));

    const setCancelState = (id: string, cancelState: CancelState) =>
        setMessages((current) => current.map((message) => (message.id === id ? { ...message, cancelState } : message)));

    return {
        messages,
        sessionId,
        sessions,
        restoring,
        send,
        note,
        reset,
        load,
        thinking: chat.isPending,
        setDraftState,
        setCancelState,
    };
}
