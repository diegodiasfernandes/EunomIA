import {
    AlarmIcon,
    ArrowSquareOutIcon,
    CalendarPlusIcon,
    CheckIcon,
    ClockCountdownIcon,
    CopyIcon,
    HourglassMediumIcon,
    ListChecksIcon,
    PaperPlaneTiltIcon,
    PlusIcon,
    SparkleIcon,
    XIcon,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { formatDue, formatDuration, formatShortDay, formatTime, plural } from "../lib/format";
import {
    productivityApi,
    useAddPreparation,
    useBriefing,
    useFollowupStatus,
    useFollowups,
    useReminderActions,
    useReminders,
    useReserveBlock,
    useSnooze,
    useSnoozeOptions,
} from "../lib/productivity";
import type { Followup, FollowupDraft, PlanEntry, Reminder, SnoozeKind, TaskPlan } from "../lib/types";
import { useToast } from "./Toast";
import { Button, IconButton, Skeleton, cn } from "./ui";

const when = (iso: string) => `${formatShortDay(iso)}, ${formatTime(iso)}`;

/** Menu "Adiar": esconde o item até o momento escolhido, sem mudar prazo nem horário. */
export function SnoozeMenu({ kind, id, label = "Adiar", compact = false, onDone }: {
    kind: SnoozeKind; id: string; label?: string; compact?: boolean; onDone?: () => void;
}) {
    const [open, setOpen] = useState(false);
    const options = useSnoozeOptions(open);
    const snooze = useSnooze();
    const toast = useToast();
    const box = useRef<HTMLDivElement>(null);

    useEffect(() => {
        if (!open) return;
        const close = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
        document.addEventListener("mousedown", close);
        return () => document.removeEventListener("mousedown", close);
    }, [open]);

    return (
        <div ref={box} className="relative" onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setOpen(false); } }}>
            {compact ? (
                <IconButton label={label} onClick={() => setOpen(!open)} aria-expanded={open} className="border border-line-strong">
                    <ClockCountdownIcon size={17} />
                </IconButton>
            ) : (
                <Button onClick={() => setOpen(!open)} aria-expanded={open} disabled={snooze.isPending}>
                    <ClockCountdownIcon size={15} /> {label}
                </Button>
            )}
            {open && (
                <div role="menu" className="absolute right-0 bottom-full z-40 mb-1 w-52 rounded-control border border-line bg-surface p-1 shadow-card">
                    <p className="px-2.5 pt-1.5 pb-1 text-[11px] text-ink-3">O prazo e o horário não mudam.</p>
                    {(options.data ?? []).map((option) => (
                        <button key={option.label} type="button" role="menuitem"
                            className="block w-full rounded-[8px] px-2.5 py-1.5 text-left text-[13px] hover:bg-sunken"
                            onClick={() => snooze.mutate({ kind, id, until: option.until }, {
                                onSuccess: () => { setOpen(false); toast("info", `Adiado até ${when(option.until)}.`); onDone?.(); },
                                onError: (error) => toast("danger", error.message),
                            })}>
                            {option.label}
                            <span className="block text-[11px] text-ink-3">{when(option.until)}</span>
                        </button>
                    ))}
                    {options.isLoading && <Skeleton className="m-2 h-8" />}
                </div>
            )}
        </div>
    );
}

function Card({ icon, title, aside, children }: { icon: ReactNode; title: string; aside?: ReactNode; children: ReactNode }) {
    return (
        <section className="rounded-card border border-line bg-surface p-4">
            <div className="flex items-center gap-3">
                <span className="grid size-9 shrink-0 place-items-center rounded-control bg-sunken text-ink-2">{icon}</span>
                <h2 className="min-w-0 flex-1 text-[14px] font-semibold">{title}</h2>
                {aside}
            </div>
            <div className="mt-2.5">{children}</div>
        </section>
    );
}

// --------------------------------------------------------------------------- lembretes

export function RemindersCard({ enabled, onAsk }: { enabled: boolean; onAsk?: (text: string) => void }) {
    const reminders = useReminders(enabled);
    const { complete, remove } = useReminderActions();
    const toast = useToast();
    if (!reminders.data) return null;
    if (!reminders.data.length) {
        return (
            <Card icon={<AlarmIcon size={18} />} title="Lembretes">
                <p className="text-[12.5px] leading-relaxed text-ink-3">
                    Peça na conversa, inclusive com repetição: “me lembre toda segunda às 9h de…”. Na hora, o lembrete
                    aparece aqui e no ícone da extensão.
                </p>
                {onAsk && (
                    <Button className="mt-3 w-full" onClick={() => onAsk("Me lembre ")}>
                        <AlarmIcon size={15} /> Criar lembrete na conversa
                    </Button>
                )}
            </Card>
        );
    }
    const items = reminders.data.filter((item) => !item.snoozed);
    if (!items.length) return null;
    const due = items.filter((item) => item.due);
    const shown = (due.length ? due : items).slice(0, 4);

    return (
        <Card icon={<AlarmIcon size={18} />} title={due.length ? plural(due.length, "Lembrete agora", "Lembretes agora") : "Próximos lembretes"}
            aside={<span className="text-[12px] text-ink-3">{items.length}</span>}>
            <ul className="divide-y divide-line">
                {shown.map((item: Reminder) => (
                    <li key={item.id} className="flex items-center gap-2 py-2">
                        <span className="min-w-0 flex-1">
                            <span className="block text-[13px] font-medium">{item.title}</span>
                            <span className={cn("block text-[11.5px]", item.due ? "text-warn" : "text-ink-3")}>
                                {item.due ? "Agora" : when(item.next_at)} · {item.rule_label}
                            </span>
                        </span>
                        {item.due && (
                            <>
                                <SnoozeMenu kind="reminder" id={item.id} compact />
                                <IconButton label={`Concluir ${item.title}`} className="border border-line-strong"
                                    onClick={() => complete.mutate(item.id, {
                                        onSuccess: (next) => toast("ok", next.rule === "once" ? "Lembrete concluído." : `Feito. Próximo: ${when(next.next_at)}.`),
                                    })}>
                                    <CheckIcon size={16} weight="bold" />
                                </IconButton>
                            </>
                        )}
                        {!item.due && (
                            <IconButton label={`Excluir lembrete ${item.title}`} onClick={() => remove.mutate(item.id)}>
                                <XIcon size={15} />
                            </IconButton>
                        )}
                    </li>
                ))}
            </ul>
            <p className="mt-1 text-[11.5px] text-ink-3">Crie lembretes pela conversa: “me lembre toda segunda às 9h de…”.</p>
        </Card>
    );
}

// --------------------------------------------------------------------------- pedidos a terceiros

function followupState(item: Followup) {
    const waiting = item.waiting_days ? `há ${plural(item.waiting_days, "dia", "dias")}` : "desde hoje";
    return `${item.status === "acknowledged" ? "Respondeu sem concluir" : "Sem resposta"} · ${waiting}`;
}

export function FollowupsCard({ enabled }: { enabled: boolean }) {
    const followups = useFollowups(enabled);
    const status = useFollowupStatus();
    const toast = useToast();
    const [drafting, setDrafting] = useState<Followup | null>(null);
    if (!enabled || !followups.data) return null;
    if (!followups.data.length) {
        return (
            <Card icon={<HourglassMediumIcon size={18} />} title="Aguardando terceiros">
                <p className="text-[12.5px] leading-relaxed text-ink-3">
                    Quando você pede algo a alguém por e-mail (“pode me enviar… até sexta?”), a varredura traz o pedido
                    para cá, com o tempo de espera e uma cobrança pronta para revisar.
                </p>
            </Card>
        );
    }
    const items = followups.data.filter((item) => !item.snoozed);
    if (!items.length) return null;

    return (
        <Card icon={<HourglassMediumIcon size={18} />} title="Aguardando terceiros"
            aside={<span className="text-[12px] text-ink-3">{items.length}</span>}>
            <ul className="divide-y divide-line">
                {items.slice(0, 5).map((item) => (
                    <li key={item.id} className="py-2.5">
                        <p className="text-[13px] font-medium">{item.title}</p>
                        <p className="text-[11.5px] text-ink-3">
                            {item.assignee_name || item.assignee_email} · {followupState(item)}
                            {item.overdue && <span className="font-medium text-danger"> · prazo vencido</span>}
                        </p>
                        {item.last_update && <p className="mt-0.5 text-[11.5px] text-ink-2">“{item.last_update}”</p>}
                        <div className="mt-2 flex flex-wrap gap-1.5">
                            <Button className="h-8 px-2.5 text-[12.5px]" onClick={() => setDrafting(item)}>
                                <PaperPlaneTiltIcon size={14} /> Preparar cobrança
                            </Button>
                            <Button className="h-8 px-2.5 text-[12.5px]" variant="ghost"
                                onClick={() => status.mutate({ id: item.id, status: "resolved_by_user" }, {
                                    onSuccess: () => toast("ok", "Marcado como resolvido."),
                                })}>
                                <CheckIcon size={14} /> Resolvido
                            </Button>
                            <SnoozeMenu kind="followup" id={item.id} compact />
                        </div>
                    </li>
                ))}
            </ul>
            <AnimatePresence>{drafting && <FollowupDraftDialog followup={drafting} onClose={() => setDrafting(null)} />}</AnimatePresence>
        </Card>
    );
}

/** Rascunho da cobrança: mostra os fatos usados e abre o Gmail para o usuário revisar e enviar. */
export function FollowupDraftDialog({ followup, onClose, initial }: { followup: Pick<Followup, "id" | "title">; onClose: () => void; initial?: FollowupDraft }) {
    const [draft, setDraft] = useState<FollowupDraft | null>(initial ?? null);
    const [error, setError] = useState<string | null>(null);
    const [body, setBody] = useState(initial?.body ?? "");
    const toast = useToast();

    useEffect(() => {
        if (initial) return;
        let active = true;
        productivityApi.draft(followup.id).then((result) => {
            if (!active) return;
            setDraft(result);
            setBody(result.body);
        }).catch((reason: Error) => active && setError(reason.message));
        return () => { active = false; };
    }, [followup.id, initial]);

    const composeUrl = draft ? (() => {
        const url = new URL(draft.gmail_compose_url);
        url.searchParams.set("body", body);
        return url.toString();
    })() : null;

    return (
        <div className="absolute inset-0 z-50 flex flex-col justify-end" role="presentation"
            onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
            <motion.button type="button" aria-label="Fechar" tabIndex={-1} onClick={onClose}
                initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="absolute inset-0 cursor-default bg-scrim" />
            <motion.div role="dialog" aria-modal="true" aria-labelledby="followup-title"
                initial={{ y: "100%" }} animate={{ y: 0 }} exit={{ y: "100%" }} transition={{ type: "spring", stiffness: 380, damping: 40 }}
                className="relative max-h-[90%] overflow-y-auto rounded-t-[20px] border-t border-line bg-surface px-4 pt-4 pb-4 shadow-sheet">
                <div className="flex items-start gap-3">
                    <div className="min-w-0 flex-1">
                        <h2 id="followup-title" className="text-[16px] font-semibold">Cobrança</h2>
                        <p className="text-[12.5px] text-ink-3">{followup.title}</p>
                    </div>
                    <IconButton label="Fechar" onClick={onClose} className="-mt-1 -mr-1"><XIcon size={18} /></IconButton>
                </div>
                {!draft && !error && <div className="mt-4 space-y-2"><Skeleton className="h-4 w-3/5" /><Skeleton className="h-24 w-full" /></div>}
                {error && <p role="alert" className="mt-4 text-[13px] text-danger">{error}</p>}
                {draft && (
                    <>
                        <p className="mt-3 text-[12px] text-ink-3">Para: <span className="text-ink">{draft.to || "sem e-mail registrado"}</span></p>
                        <label className="mt-2 block">
                            <span className="text-[12px] font-semibold text-ink-2">Mensagem (edite à vontade)</span>
                            <textarea value={body} onChange={(event) => setBody(event.target.value)} rows={7}
                                className="mt-1 w-full rounded-control border border-line-strong bg-surface p-2.5 text-[13px] leading-relaxed" />
                        </label>
                        <div className="mt-2 rounded-control bg-sunken p-2.5 text-[11.5px] text-ink-2">
                            <p className="font-semibold">Baseado no histórico</p>
                            <ul className="mt-0.5 list-disc pl-4">{draft.facts.map((fact) => <li key={fact}>{fact}</li>)}</ul>
                            {draft.generated_by === "template" && <p className="mt-1 text-ink-3">Texto padrão: a IA não estava disponível.</p>}
                        </div>
                        <p className="mt-2 text-[11.5px] text-ink-3">A EunomIA não envia mensagens. Revise e envie pelo Gmail.</p>
                        <div className="mt-3 flex gap-2">
                            <Button className="flex-1" onClick={() => void navigator.clipboard?.writeText(body).then(() => toast("ok", "Mensagem copiada."))}>
                                <CopyIcon size={15} /> Copiar
                            </Button>
                            <Button variant="primary" className="flex-[1.4]" disabled={!draft.to}
                                onClick={() => composeUrl && window.open(composeUrl, "_blank", "noopener,noreferrer")}>
                                <ArrowSquareOutIcon size={15} /> Abrir no Gmail
                            </Button>
                        </div>
                    </>
                )}
            </motion.div>
        </div>
    );
}

// --------------------------------------------------------------------------- planejamento

export function PlanCard({ onOpen }: { onOpen: () => void }) {
    return (
        <Card icon={<ListChecksIcon size={18} />} title="Planejar tarefas">
            <p className="text-[12.5px] leading-relaxed text-ink-3">
                Encaixa as tarefas abertas nos horários livres da agenda, do prazo mais próximo para o mais distante.
            </p>
            <Button className="mt-3 w-full" onClick={onOpen}>Ver sugestão de horários</Button>
        </Card>
    );
}

const ESTIMATES = [15, 30, 45, 60, 90, 120, 180, 240, 360, 480];

const PLAN_NOTE: Record<PlanEntry["result"], string> = {
    scheduled: "",
    no_due: "sem prazo",
    overdue: "prazo vencido",
    no_slot: "sem horário livre antes do prazo",
    after_horizon: "prazo depois do período planejado",
};

export function PlanSheet({ onClose }: { onClose: () => void }) {
    const [days, setDays] = useState(5);
    const [plan, setPlan] = useState<TaskPlan | null>(null);
    const [error, setError] = useState<string | null>(null);
    const [reserved, setReserved] = useState<Set<string>>(new Set());
    const [reload, setReload] = useState(0);
    const [estimating, setEstimating] = useState<string | null>(null);
    const reserve = useReserveBlock();
    const toast = useToast();

    useEffect(() => {
        let active = true;
        setError(null);
        productivityApi.plan(days).then((result) => active && setPlan(result)).catch((reason: Error) => active && setError(reason.message));
        return () => { active = false; };
    }, [days, reload]);

    /** Ajusta a duração estimada e refaz o plano com ela (o padrão é 1 hora por tarefa). */
    function changeEstimate(entry: PlanEntry, minutes: number) {
        setEstimating(entry.task_id);
        productivityApi.estimate(entry.task_id, minutes)
            .then(() => setReload((value) => value + 1))
            .catch((reason: Error) => toast("danger", reason.message))
            .finally(() => setEstimating(null));
    }

    return (
        <div className="absolute inset-0 z-20 flex flex-col justify-end"
            onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
            <motion.button type="button" aria-label="Fechar" tabIndex={-1} onClick={onClose}
                initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="absolute inset-0 cursor-default bg-scrim" />
            <motion.div role="dialog" aria-modal="true" aria-labelledby="plan-title"
                initial={{ y: "100%" }} animate={{ y: 0 }} exit={{ y: "100%" }} transition={{ type: "spring", stiffness: 380, damping: 40 }}
                className="relative max-h-[88%] overflow-y-auto rounded-t-[20px] border-t border-line bg-surface px-4 pt-4 pb-4 shadow-sheet">
                <div className="flex items-start gap-3">
                    <span className="grid size-10 shrink-0 place-items-center rounded-control bg-accent-soft text-accent"><ListChecksIcon size={20} /></span>
                    <div className="min-w-0 flex-1">
                        <h2 id="plan-title" className="text-[16px] font-semibold">Planejar tarefas</h2>
                        <p className="mt-0.5 text-[12.5px] leading-relaxed text-ink-3">Horários livres entre 9h e 18h, em dias úteis. Nada é reservado sem você.</p>
                    </div>
                    <IconButton label="Fechar" onClick={onClose} className="-mt-1 -mr-1"><XIcon size={18} /></IconButton>
                </div>
                <div className="mt-3 flex flex-wrap gap-1.5" role="group" aria-label="Período">
                    {[3, 5, 10].map((value) => (
                        <button key={value} type="button" aria-pressed={days === value} onClick={() => { setPlan(null); setDays(value); }}
                            className={cn("h-8 flex-auto rounded-full border px-3 text-[12.5px]",
                                days === value ? "border-accent bg-accent-soft text-accent-ink" : "border-line-strong text-ink-2")}>
                            {value} dias
                        </button>
                    ))}
                </div>
                {plan?.warning && <p className="mt-3 rounded-control bg-warn-soft p-2.5 text-[12px] text-warn" role="status">{plan.warning}</p>}
                {error && <p role="alert" className="mt-3 text-[13px] text-danger">{error}</p>}
                {!plan && !error && <div className="mt-4 space-y-2"><Skeleton className="h-12 w-full" /><Skeleton className="h-12 w-full" /></div>}
                {plan && !plan.plan.length && <p className="mt-4 text-[13px] text-ink-3">Você não tem tarefas abertas para planejar.</p>}
                {plan && plan.plan.length > 0 && (
                    <ul className="mt-3 divide-y divide-line">
                        {plan.plan.map((entry) => (
                            <li key={entry.task_id} className="flex items-center gap-2 py-2.5">
                                <span className="min-w-0 flex-1">
                                    <span className="block text-[13px] font-medium">{entry.title}</span>
                                    <span className="block text-[11.5px] text-ink-3">
                                        {entry.slot_start ? `${when(entry.slot_start)}–${formatTime(entry.slot_end!)}` : "—"}
                                        {entry.due_at ? ` · prazo ${formatDue(entry.due_at)}` : ""}
                                    </span>
                                    {PLAN_NOTE[entry.result] && (
                                        <span className={cn("block text-[11.5px]", entry.result === "scheduled" || entry.result === "no_due" ? "text-ink-3" : "text-warn")}>
                                            {PLAN_NOTE[entry.result]}
                                        </span>
                                    )}
                                    <label className="mt-1 flex items-center gap-1.5 text-[11.5px] text-ink-3">
                                        Duração
                                        <select value={entry.estimate_minutes} disabled={estimating !== null}
                                            aria-label={`Duração estimada de ${entry.title}`}
                                            onChange={(event) => changeEstimate(entry, Number(event.target.value))}
                                            className="h-7 rounded-control border border-line-strong bg-surface px-1.5 text-[12px] text-ink disabled:opacity-55">
                                            {[...new Set([...ESTIMATES, entry.estimate_minutes])].sort((a, b) => a - b).map((minutes) => (
                                                <option key={minutes} value={minutes}>{formatDuration(minutes)}</option>
                                            ))}
                                        </select>
                                    </label>
                                </span>
                                {entry.slot_start && (
                                    <Button className="h-8 px-2.5 text-[12.5px]" disabled={reserved.has(entry.task_id) || reserve.isPending}
                                        onClick={() => reserve.mutate({ taskId: entry.task_id, start: entry.slot_start!, end: entry.slot_end! }, {
                                            onSuccess: () => {
                                                setReserved(new Set([...reserved, entry.task_id]));
                                                toast("ok", "Bloco enviado para Aprovações. O Google só muda depois que você confirmar.");
                                            },
                                            onError: (reason) => toast("danger", reason.message),
                                        })}>
                                        {reserved.has(entry.task_id) ? <><CheckIcon size={14} /> Reservado</> : <><CalendarPlusIcon size={14} /> Reservar</>}
                                    </Button>
                                )}
                            </li>
                        ))}
                    </ul>
                )}
            </motion.div>
        </div>
    );
}

// --------------------------------------------------------------------------- preparação de reunião

export function BriefingSection({ meetingId }: { meetingId: string }) {
    const [open, setOpen] = useState(false);
    const briefing = useBriefing(meetingId, open);
    const add = useAddPreparation(meetingId);
    const [title, setTitle] = useState("");
    const [summary, setSummary] = useState<string | null>(null);
    const [summarizing, setSummarizing] = useState(false);
    const toast = useToast();
    const data = briefing.data;

    function submit(event: FormEvent) {
        event.preventDefault();
        if (!title.trim()) return;
        add.mutate(title.trim(), {
            onSuccess: () => { setTitle(""); toast("ok", "Preparação enviada para Aprovações."); void briefing.refetch(); },
            onError: (reason) => toast("danger", reason.message),
        });
    }

    async function summarize() {
        setSummarizing(true);
        try {
            const result = await productivityApi.briefing(meetingId, true);
            setSummary(result.summary ?? "O resumo não está disponível agora. Os dados abaixo continuam válidos.");
        } catch (reason) {
            toast("danger", (reason as Error).message);
        } finally {
            setSummarizing(false);
        }
    }

    return (
        <section className="mt-3 rounded-card border border-line bg-surface">
            <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}
                className="flex w-full items-center justify-between gap-2 px-3.5 py-3 text-left">
                <span className="flex items-center gap-2 text-[13px] font-semibold"><SparkleIcon size={15} /> Preparação da reunião</span>
                {data && <span className="text-[11.5px] text-ink-3">{data.preparation_open ? plural(data.preparation_open, "preparação aberta", "preparações abertas") : ""}</span>}
            </button>
            {open && (
                <div className="border-t border-line px-3.5 pt-3 pb-3.5 text-[12.5px]">
                    {briefing.isLoading && <Skeleton className="h-16 w-full" />}
                    {data && (
                        <div className="space-y-3">
                            <div>
                                <Button className="h-8 w-full text-[12.5px]" onClick={() => void summarize()} disabled={summarizing}>
                                    <SparkleIcon size={14} /> {summarizing ? "Preparando resumo…" : "Resumo para chegar preparado"}
                                </Button>
                                {summary && <p className="mt-2 whitespace-pre-wrap rounded-control bg-sunken p-2.5 leading-relaxed">{summary}</p>}
                            </div>
                            <div>
                                <p className="font-semibold text-ink-2">O que fazer antes</p>
                                {data.preparation.length ? (
                                    <ul className="mt-1 space-y-1">
                                        {data.preparation.map((item) => (
                                            <li key={item.id} className="flex items-start gap-2">
                                                <CheckIcon size={13} className={cn("mt-0.5 shrink-0", item.status === "done" ? "text-ok" : "text-ink-3")} />
                                                <span className="min-w-0 flex-1">{item.title}
                                                    {item.due_at && <span className="text-ink-3"> · até {formatDue(item.due_at)}</span>}
                                                    {item.status === "pending" && <span className="text-ink-3"> · aguardando aprovação</span>}
                                                </span>
                                            </li>
                                        ))}
                                    </ul>
                                ) : <p className="mt-1 text-ink-3">Nenhuma preparação registrada.</p>}
                                <form onSubmit={submit} className="mt-2 flex gap-1.5">
                                    <label htmlFor={`prep-${meetingId}`} className="sr-only">Nova tarefa de preparação</label>
                                    <input id={`prep-${meetingId}`} value={title} onChange={(event) => setTitle(event.target.value)} maxLength={200}
                                        placeholder="Ex.: revisar a proposta" className="h-8 min-w-0 flex-1 rounded-control border border-line-strong bg-surface px-2.5 text-[12.5px]" />
                                    <Button type="submit" className="h-8 px-2.5 text-[12.5px]" disabled={!title.trim() || add.isPending}>
                                        <PlusIcon size={14} /> Adicionar
                                    </Button>
                                </form>
                            </div>
                            {data.followups.length > 0 && (
                                <div>
                                    <p className="font-semibold text-ink-2">Pendências com os participantes</p>
                                    <ul className="mt-1 list-disc pl-4">{data.followups.map((item) => <li key={item.id}>{item.title} — {item.assignee_name || item.assignee_email}</li>)}</ul>
                                </div>
                            )}
                            {data.recent_emails.length > 0 && (
                                <div>
                                    <p className="font-semibold text-ink-2">E-mails recentes dos participantes</p>
                                    <ul className="mt-1 space-y-0.5">{data.recent_emails.map((item) => (
                                        <li key={`${item.subject}-${item.received_at}`}>{item.subject} <span className="text-ink-3">· {formatShortDay(item.received_at)}</span></li>
                                    ))}</ul>
                                </div>
                            )}
                            {data.conflicts.length > 0 && (
                                <p className="rounded-control bg-warn-soft p-2 text-warn" role="status">
                                    Conflito de horário com {data.conflicts.map((item) => item.title).join(", ")}.
                                </p>
                            )}
                        </div>
                    )}
                </div>
            )}
        </section>
    );
}
