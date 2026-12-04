import {
    ArrowRightIcon,
    CalendarPlusIcon,
    CheckIcon,
    FlagIcon,
    PlusIcon,
    SparkleIcon,
    TrashIcon,
    UsersIcon,
    WarningCircleIcon,
} from "@phosphor-icons/react";
import { motion, useReducedMotion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { formatShortDay, formatTime } from "../lib/format";
import { useAddDraft, useRefresh } from "../lib/queries";
import type { ChatEventRef } from "../lib/types";
import type { CancelState, ChatMessage, DraftState } from "../lib/useChatSession";
import { ItemMeta } from "./item-parts";
import { useToast } from "./Toast";
import { Button, Pill, cn } from "./ui";

const SUGGESTIONS = [
    "Quero marcar uma reunião com a Mariana",
    "O que eu tenho amanhã?",
    "Preciso entregar o relatório até sexta",
];

const STATUS_LABEL: Record<string, string> = {
    confirmed: "Confirmado",
    pending: "Aguardando aprovação",
    detected: "Aguardando aprovação",
    google: "Google",
};

function refWhen(event: ChatEventRef) {
    if (event.all_day) return `${formatShortDay(event.starts_at)} · dia inteiro`;
    return `${formatShortDay(event.starts_at)} · ${formatTime(event.starts_at)}`;
}

function AgendaList({ events }: { events: ChatEventRef[] }) {
    return (
        <ol className="mt-2.5 divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
            {events.map((event, index) => (
                <li key={event.ref} className="flex items-center gap-2.5 px-3 py-2">
                    <span className="w-4 shrink-0 text-[11.5px] font-semibold text-ink-3 tabular-nums">{index + 1}</span>
                    <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] font-medium">{event.title}</span>
                        <span className="block text-[11.5px] text-ink-3">{refWhen(event)}</span>
                    </span>
                    <Pill tone={event.status === "confirmed" ? "ok" : event.status === "google" ? "muted" : "accent"}>
                        {STATUS_LABEL[event.status] ?? event.status}
                    </Pill>
                </li>
            ))}
        </ol>
    );
}

/** EV-10: o cancelamento só acontece pelo botão e a mensagem final reflete o retorno real do backend. */
function CancelCard({
    message,
    onState,
    onNote,
}: {
    message: ChatMessage;
    onState: (state: CancelState) => void;
    onNote: (text: string) => Promise<void>;
}) {
    const refresh = useRefresh();
    const [busy, setBusy] = useState(false);
    const events = message.cancel ?? [];

    async function confirm() {
        setBusy(true);
        const done: string[] = [];
        const failed: string[] = [];
        for (const event of events) {
            try {
                await api.setMeetingStatus(event.ref, "cancelled");
                done.push(event.title);
            } catch (error) {
                failed.push(`${event.title} (${error instanceof Error ? error.message : "erro"})`);
            }
        }
        await refresh();
        setBusy(false);
        onState("done");
        const parts = [];
        if (done.length) parts.push(`Cancelado: ${done.join("; ")}.`);
        if (failed.length) parts.push(`Não foi possível cancelar: ${failed.join("; ")}.`);
        await onNote(parts.join(" "));
    }

    return (
        <div className="mt-2.5 rounded-card border border-line bg-surface p-3.5 shadow-card">
            <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-danger">
                <TrashIcon size={15} weight="bold" /> Cancelar {events.length === 1 ? "compromisso" : `${events.length} compromissos`}
            </span>
            <AgendaList events={events} />
            {message.cancelState === "open" ? (
                <div className="mt-3 flex gap-1.5">
                    <Button variant="primary" className="flex-1 !bg-danger" onClick={() => void confirm()} disabled={busy}>
                        {busy ? "Cancelando..." : "Confirmar cancelamento"}
                    </Button>
                    <Button variant="ghost" onClick={() => onState("dismissed")} disabled={busy}>Manter</Button>
                </div>
            ) : (
                <p className="mt-3 text-[12.5px] text-ink-3">
                    {message.cancelState === "done" ? "Resultado registrado abaixo." : "Nada foi cancelado."}
                </p>
            )}
        </div>
    );
}

function DraftCard({
    message,
    onState,
    onReview,
}: {
    message: ChatMessage;
    onState: (state: DraftState) => void;
    onReview: () => void;
}) {
    const toast = useToast();
    const add = useAddDraft();
    const draft = message.draft;
    if (!draft) return null;
    const isMeeting = draft.kind === "meeting";

    function confirm() {
        if (!draft) return;
        add.mutate(draft, {
            onSuccess: () => {
                onState("added");
                toast(
                    "ok",
                    isMeeting
                        ? "Reunião enviada para aprovações."
                        : "Prazo enviado para aprovações.",
                );
            },
        });
    }

    return (
        <div className="mt-2.5 rounded-card border border-line bg-surface p-3.5 shadow-card">
            <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-accent-ink">
                {isMeeting ? (
                    <CalendarPlusIcon size={15} weight="bold" />
                ) : (
                    <FlagIcon size={15} weight="bold" />
                )}
                {isMeeting ? "Nova reunião" : "Novo prazo"}
            </span>
            <p className="mt-1 text-[14px] leading-snug font-semibold">{draft.record.title}</p>
            <ItemMeta item={draft} className="mt-1.5" />
            {draft.kind === "meeting" && draft.record.participants.length > 0 && (
                <p className="mt-1.5 flex items-start gap-1.5 text-[12.5px] text-ink-2">
                    <UsersIcon size={15} className="mt-px shrink-0 text-ink-3" />
                    <span className="min-w-0 break-words">{draft.record.participants.join(", ")}</span>
                </p>
            )}

            {message.draftState === "superseded" ? (
                <p className="mt-3 text-[12.5px] text-ink-3">Versão anterior deste rascunho.</p>
            ) : message.draftState === "open" ? (
                <>
                    <div className="mt-3 flex gap-1.5">
                        <Button
                            variant="primary"
                            className="flex-1"
                            onClick={confirm}
                            disabled={add.isPending}
                        >
                            <CheckIcon size={15} weight="bold" />
                            {add.isPending ? "Enviando..." : "Enviar para aprovações"}
                        </Button>
                        <Button
                            variant="ghost"
                            onClick={() => onState("dismissed")}
                            disabled={add.isPending}
                        >
                            Descartar
                        </Button>
                    </div>
                    {add.error && (
                        <p role="alert" className="mt-2 text-[12.5px] text-danger">
                            {add.error.message}
                        </p>
                    )}
                </>
            ) : message.draftState === "added" ? (
                <button
                    type="button"
                    onClick={onReview}
                    className="mt-3 inline-flex items-center gap-1.5 text-[12.5px] font-medium text-ok hover:underline"
                >
                    <CheckIcon size={14} weight="bold" />
                    Em aprovações. Revisar agora
                    <ArrowRightIcon size={13} weight="bold" />
                </button>
            ) : (
                <p className="mt-3 text-[12.5px] text-ink-3">Descartado.</p>
            )}
        </div>
    );
}

export function ConversationView({
    messages,
    thinking,
    restoring,
    onDraftState,
    onCancelState,
    onNote,
    onReset,
    onSuggestion,
    onReview,
}: {
    messages: ChatMessage[];
    thinking: boolean;
    restoring: boolean;
    onDraftState: (id: string, state: DraftState) => void;
    onCancelState: (id: string, state: CancelState) => void;
    onNote: (text: string) => Promise<void>;
    onReset: () => void;
    onSuggestion: (text: string) => void;
    onReview: () => void;
}) {
    const end = useRef<HTMLDivElement>(null);
    const reduce = useReducedMotion();

    useEffect(() => {
        // scrollIntoView could also scroll the Calendar page that hosts this iframe.
        const scroller = end.current?.closest("main");
        scroller?.scrollTo({ top: scroller.scrollHeight, behavior: reduce ? "auto" : "smooth" });
    }, [messages.length, thinking, reduce]);

    if (!messages.length) {
        if (restoring) {
            return <p className="px-5 py-7 text-[13px] text-ink-3">Recuperando a conversa…</p>;
        }
        return (
            <div className="px-5 py-7">
                <span className="grid size-11 place-items-center rounded-card bg-accent-soft text-accent">
                    <SparkleIcon size={22} weight="fill" />
                </span>
                <h2 className="mt-3 text-[15px] font-semibold">Peça em linguagem natural</h2>
                <p className="mt-1 max-w-[36ch] text-[13px] leading-relaxed text-ink-3">
                    Marque reuniões aos poucos, consulte a agenda ou registre prazos. A EunomIA pergunta
                    o que faltar, lembra do que já foi dito e só cria algo depois da sua confirmação.
                </p>
                <div className="mt-5 flex flex-col items-start gap-2">
                    {SUGGESTIONS.map((text) => (
                        <button
                            key={text}
                            type="button"
                            onClick={() => onSuggestion(text)}
                            className="rounded-full border border-line-strong bg-surface px-3.5 py-1.5 text-left text-[12.5px] text-ink-2 transition-colors hover:border-accent hover:text-accent-ink active:translate-y-px"
                        >
                            {text}
                        </button>
                    ))}
                </div>
                <p className="mt-6 text-[11.5px] text-ink-3">
                    A IA pode errar. Revise cada item antes de confirmar.
                </p>
            </div>
        );
    }

    return (
        <div className="space-y-4 px-4 py-4">
            <div className="-mt-1 flex justify-end">
                <Button variant="ghost" className="h-7 px-2 text-[12px]" onClick={onReset} disabled={thinking}>
                    <PlusIcon size={13} weight="bold" /> Nova conversa
                </Button>
            </div>
            {messages.map((message) => (
                <motion.div
                    key={message.id}
                    initial={{ opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className={cn("flex gap-2.5", message.role === "user" && "justify-end")}
                >
                    {message.role === "assistant" && (
                        <span
                            className={cn(
                                "mt-0.5 grid size-6 shrink-0 place-items-center rounded-full",
                                message.failed
                                    ? "bg-danger-soft text-danger"
                                    : "bg-accent text-on-accent",
                            )}
                        >
                            {message.failed ? (
                                <WarningCircleIcon size={14} weight="fill" />
                            ) : (
                                <SparkleIcon size={13} weight="fill" />
                            )}
                        </span>
                    )}
                    <div
                        className={cn(
                            "min-w-0",
                            message.role === "user" ? "max-w-[82%]" : "flex-1",
                        )}
                    >
                        <p
                            className={cn(
                                "text-[13.5px] leading-relaxed whitespace-pre-wrap",
                                message.role === "user" &&
                                    "rounded-card rounded-br-md bg-accent-soft px-3.5 py-2 text-ink",
                                message.failed && "text-danger",
                            )}
                        >
                            {message.text}
                        </p>
                        {message.draft && (
                            <DraftCard
                                message={message}
                                onState={(state) => onDraftState(message.id, state)}
                                onReview={onReview}
                            />
                        )}
                        {message.events && <AgendaList events={message.events} />}
                        {message.cancel && (
                            <CancelCard
                                message={message}
                                onState={(state) => onCancelState(message.id, state)}
                                onNote={onNote}
                            />
                        )}
                    </div>
                </motion.div>
            ))}
            {thinking && (
                <div className="flex items-center gap-2.5" aria-label="EunomIA está respondendo">
                    <span className="grid size-6 place-items-center rounded-full bg-accent text-on-accent">
                        <SparkleIcon size={13} weight="fill" />
                    </span>
                    <span className="flex gap-1">
                        {[0, 1, 2].map((dot) => (
                            <span
                                key={dot}
                                className="size-1.5 rounded-full bg-ink-3 motion-safe:animate-typing"
                                style={{ animationDelay: `${dot * 0.15}s` }}
                            />
                        ))}
                    </span>
                </div>
            )}
            <div ref={end} />
        </div>
    );
}
