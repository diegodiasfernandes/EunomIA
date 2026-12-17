import {
    PaperPlaneTiltIcon,
    EnvelopeSimpleIcon,
    ArrowSquareOutIcon,
    ArrowRightIcon,
    CalendarPlusIcon,
    CaretRightIcon,
    CheckIcon,
    FlagIcon,
    SparkleIcon,
    TrashIcon,
    UsersIcon,
    WarningCircleIcon,
} from "@phosphor-icons/react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import { formatShortDay, formatTime } from "../lib/format";
import { useAddDraft, useRefresh } from "../lib/queries";
import type { ChatEventRef, FollowupDraft } from "../lib/types";
import { FollowupDraftDialog } from "./Productivity";
import type { CancelState, ChatMessage, DraftState } from "../lib/useChatSession";
import { ItemMeta } from "./item-parts";
import { useToast } from "./Toast";
import { Button, Pill, cn } from "./ui";

// Exemplos que só preenchem o campo; nada é enviado sem o usuário tocar em Enviar.
const SUGGESTIONS = [
    "Quero marcar uma reunião com a Mariana",
    "O que eu tenho amanhã?",
    "Preciso entregar o relatório até sexta",
    "O que estou aguardando?",
    "Me lembre toda segunda às 9h de enviar o relatório",
    "Organize minhas tarefas pela agenda",
];

const STATUS_LABEL: Record<string, string> = {
    confirmed: "Confirmado",
    pending: "Aguardando aprovação",
    detected: "Aguardando aprovação",
    google: "Google",
    cancelled: "Cancelado",
    rejected: "Ignorado",
    done: "Concluída",
    overdue: "Vencida",
    open_task: "Aberta",
};

function refWhen(event: ChatEventRef) {
    if (event.no_date || !event.starts_at) return "Sem prazo";
    const prefix = event.kind === "task" ? "Prazo " : "";
    if (event.all_day) return `${formatShortDay(event.starts_at)} · dia inteiro`;
    return `${prefix}${formatShortDay(event.starts_at)} · ${formatTime(event.starts_at)}`;
}

function statusTone(status: string) {
    if (status === "confirmed" || status === "done" || status === "open_task") return "ok" as const;
    if (status === "overdue") return "danger" as const;
    if (status === "pending" || status === "detected") return "accent" as const;
    return "muted" as const;
}

/** MEL-03: cada item exibido pelo chat abre o registro correspondente, sem perder a conversa. */
function AgendaList({ events, onOpen }: { events: ChatEventRef[]; onOpen?: (event: ChatEventRef) => void }) {
    return (
        <ol className="mt-2.5 divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
            {events.map((event, index) => {
                const content = (
                    <>
                        <span className="w-4 shrink-0 text-[11.5px] font-semibold text-ink-3 tabular-nums">{index + 1}</span>
                        <span className="min-w-0 flex-1">
                            <span className="block truncate text-[13px] font-medium">{event.title}</span>
                            <span className="block text-[11.5px] text-ink-3">{refWhen(event)}</span>
                        </span>
                        <Pill tone={statusTone(event.status)}>{STATUS_LABEL[event.status] ?? event.status}</Pill>
                    </>
                );
                return (
                    <li key={event.ref}>
                        {onOpen ? (
                            <button
                                type="button"
                                onClick={() => onOpen(event)}
                                aria-label={`Abrir ${event.title}`}
                                className="flex w-full items-center gap-2.5 px-3 py-2 text-left hover:bg-sunken focus-visible:bg-sunken"
                            >
                                {content}
                                <CaretRightIcon size={13} className="shrink-0 text-ink-3" />
                            </button>
                        ) : (
                            <span className="flex items-center gap-2.5 px-3 py-2">{content}</span>
                        )}
                    </li>
                );
            })}
        </ol>
    );
}

function SavedCard({ message, onOpen }: { message: ChatMessage; onOpen: (event: ChatEventRef) => void }) {
    const saved = message.saved;
    if (!saved) return null;
    const isMeeting = saved.kind === "meeting";
    const ref: ChatEventRef = {
        ref: isMeeting ? saved.record.id : `task:${saved.record.id}`,
        title: saved.record.title,
        starts_at: isMeeting ? saved.record.starts_at : (saved.record.due_at ?? ""),
        status: saved.record.status,
        source: "eunomia",
        kind: isMeeting ? "meeting" : "task",
    };
    return (
        <button
            type="button"
            onClick={() => onOpen(ref)}
            className="mt-2.5 block w-full rounded-card border border-line bg-surface p-3 text-left shadow-card hover:border-line-strong"
        >
            <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-ok">
                <CheckIcon size={14} weight="bold" /> {message.savedLabel}
            </span>
            <span className="mt-1 block text-[13.5px] leading-snug font-semibold">{saved.record.title}</span>
            <ItemMeta item={saved} className="mt-1" />
            {isMeeting && saved.record.conflict && (
                <span className="mt-1.5 flex items-center gap-1.5 text-[12px] text-warn">
                    <WarningCircleIcon size={14} weight="bold" /> Há conflito neste horário; veja a mensagem acima.
                </span>
            )}
            <span className="mt-1.5 inline-flex items-center gap-1 text-[12px] font-medium text-accent-ink">
                Abrir registro <ArrowRightIcon size={12} weight="bold" />
            </span>
        </button>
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
    onSuggestion,
    onReview,
    onOpen,
    onSend,
    onPlan,
}: {
    messages: ChatMessage[];
    thinking: boolean;
    restoring: boolean;
    onDraftState: (id: string, state: DraftState) => void;
    onCancelState: (id: string, state: CancelState) => void;
    onNote: (text: string) => Promise<void>;
    onSuggestion: (text: string) => void;
    onReview: () => void;
    onOpen: (event: ChatEventRef) => void;
    onSend: (text: string) => void;
    onPlan?: () => void;
}) {
    const end = useRef<HTMLDivElement>(null);
    const [draftFor, setDraftFor] = useState<{ id: string; title: string; draft?: FollowupDraft } | null>(null);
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
            <div className="px-5 pt-14 pb-7">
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

    // pt-14: espaço para a barra de histórico e nova conversa, que fica sobre o canto superior da conversa.
    return (
        <div className="space-y-4 px-4 pt-14 pb-4">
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
                        {message.saved && <SavedCard message={message} onOpen={onOpen} />}
                        {message.events && <AgendaList events={message.events} onOpen={onOpen} />}
                        {message.cancel && (
                            <CancelCard
                                message={message}
                                onState={(state) => onCancelState(message.id, state)}
                                onNote={onNote}
                            />
                        )}
                        {message.followups && (
                            <ul className="mt-2 divide-y divide-line overflow-hidden rounded-card border border-line bg-surface">
                                {message.followups.map((item) => (
                                    <li key={item.id} className="flex items-center gap-2 px-3 py-2">
                                        <span className="min-w-0 flex-1 text-[12.5px]">
                                            <span className="block font-medium">{item.title}</span>
                                            <span className="block text-[11.5px] text-ink-3">{item.assignee_name || item.assignee_email}{item.overdue ? " · prazo vencido" : ""}</span>
                                        </span>
                                        <Button className="h-8 px-2.5 text-[12px]" onClick={() => setDraftFor({ id: item.id, title: item.title })}>
                                            <PaperPlaneTiltIcon size={13} /> Cobrança
                                        </Button>
                                    </li>
                                ))}
                            </ul>
                        )}
                        {message.followupDraft && (
                            <Button className="mt-2" onClick={() => setDraftFor({ id: message.followupDraft!.id, title: message.followupDraft!.subject, draft: message.followupDraft })}>
                                <PaperPlaneTiltIcon size={14} /> Revisar e abrir no Gmail
                            </Button>
                        )}
                        {message.sources && (
                            <ul className="mt-2 space-y-1" aria-label="Fontes">
                                {message.sources.map((source) => (
                                    <li key={source.id}>
                                        <a href={source.gmail_url.startsWith("https://") ? source.gmail_url : undefined} target="_blank" rel="noopener noreferrer"
                                            className="flex items-start gap-2 rounded-control border border-line bg-surface px-3 py-2 text-[12.5px] hover:bg-sunken">
                                            <EnvelopeSimpleIcon size={14} className="mt-0.5 shrink-0 text-ink-3" />
                                            <span className="min-w-0 flex-1">
                                                <span className="block font-medium">{source.subject}</span>
                                                <span className="block text-[11.5px] text-ink-3">{source.sender.split("<")[0].trim() || source.sender} · {formatShortDay(source.received_at)}</span>
                                            </span>
                                            <ArrowSquareOutIcon size={13} className="mt-0.5 shrink-0 text-ink-3" />
                                        </a>
                                    </li>
                                ))}
                            </ul>
                        )}
                        {message.briefingEventId && (
                            <Button className="mt-2" onClick={() => onOpen({ ref: message.briefingEventId!, title: "", starts_at: "", status: "", source: "eunomia" } as ChatEventRef)}>
                                Abrir a reunião
                            </Button>
                        )}
                        {message.plan && onPlan && (
                            <Button className="mt-2" onClick={onPlan}>
                                <CalendarPlusIcon size={14} /> Ver e reservar horários
                            </Button>
                        )}
                        {message.queued && message.id === messages[messages.length - 1]?.id && (
                            <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Pedidos na fila">
                                {message.queued.map((text) => (
                                    <button key={text} type="button" onClick={() => onSend(text)}
                                        className="rounded-full border border-line-strong bg-surface px-3 py-1.5 text-left text-[12px] text-ink-2 hover:border-accent hover:text-accent-ink">
                                        Tratar agora: {text}
                                    </button>
                                ))}
                            </div>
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
            <AnimatePresence>
                {draftFor && <FollowupDraftDialog followup={draftFor} initial={draftFor.draft} onClose={() => setDraftFor(null)} />}
            </AnimatePresence>
        </div>
    );
}
