import {
    CalendarPlusIcon,
    ChecksIcon,
    CalendarXIcon,
    ClockCounterClockwiseIcon,
    CheckCircleIcon,
    EnvelopeSimpleIcon,
    FlagIcon,
    GoogleLogoIcon,
} from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import type { ComponentProps } from "react";
import { AgendaRecords } from "./Agenda";
import { formatDue, parseSenders, plural, sourceLabel } from "../lib/format";
import { useSnooze } from "../lib/productivity";
import type { ApprovalItem, GoogleStatus, Meeting } from "../lib/types";
import {
    ActionBar,
    Assumptions,
    ConflictNote,
    ItemMeta,
    senderSummary,
    useItemActions,
} from "./item-parts";
import { Avatars, Button, SectionTitle, Skeleton, cn } from "./ui";

function ApprovalCard({
    item,
    calendarConnected,
    tasksConnected,
    onOpen,
    onEdit,
}: {
    item: ApprovalItem;
    calendarConnected: boolean;
    tasksConnected: boolean;
    onOpen: () => void;
    onEdit: () => void;
}) {
    const actions = useItemActions(item);
    const people = parseSenders(item.record.sender);
    const isMeeting = item.kind === "meeting";

    return (
        <article className="rounded-card border border-line bg-surface p-4 shadow-card">
            <div className="mb-1.5 flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-accent-ink">
                    {isMeeting ? (
                        <CalendarPlusIcon size={15} weight="bold" />
                    ) : (
                        <FlagIcon size={15} weight="bold" />
                    )}
                    {item.record.pending_action === "cancel"
                        ? "Cancelamento identificado"
                        : item.record.pending_action === "update"
                          ? "Alteração identificada"
                          : isMeeting
                            ? "Reunião identificada"
                            : "Prazo identificado"}
                </span>
                <span className="text-[11.5px] text-ink-3">
                    via {sourceLabel(item.record.source).toLowerCase()}
                </span>
            </div>

            <button
                type="button"
                onClick={onOpen}
                className="block w-full rounded-sm text-left text-[15px] leading-snug font-semibold tracking-[-0.005em] text-ink transition-colors hover:text-accent-ink"
            >
                {item.record.title}
            </button>

            <ItemMeta item={item} className="mt-2" />

            {people.length > 0 && (
                <div className="mt-3 flex min-w-0 items-center gap-2.5">
                    <Avatars people={people} />
                    <span className="truncate text-[12.5px] text-ink-3">
                        {senderSummary(people)}
                    </span>
                </div>
            )}
            {item.record.inbox_email && (
                <p className="mt-2 truncate text-[11.5px] text-ink-3">
                    Caixa de entrada: {item.record.inbox_email.split(",").join(", ")}
                </p>
            )}

            {isMeeting && <ConflictNote meeting={item.record} className="mt-3" />}
            <Assumptions items={item.record.inferred_fields} className="mt-3" />

            <div className="mt-4">
                <ActionBar
                    item={item}
                    actions={actions}
                    calendarConnected={calendarConnected}
                    tasksConnected={tasksConnected}
                    onEdit={onEdit}
                />
            </div>
        </article>
    );
}

function SnoozedList({ items }: { items: ApprovalItem[] }) {
    const snooze = useSnooze();
    if (!items.length) return null;
    return (
        <details className="mt-4 rounded-card border border-line bg-surface px-3.5 py-2.5">
            <summary className="cursor-pointer text-[12.5px] font-medium text-ink-2">
                {plural(items.length, "item adiado", "itens adiados")}
            </summary>
            <ul className="mt-2 divide-y divide-line">
                {items.map((item) => (
                    <li key={item.record.id} className="flex items-center gap-2 py-2">
                        <span className="min-w-0 flex-1 text-[12.5px]">
                            <span className="block font-medium">{item.record.title}</span>
                            <span className="block text-[11.5px] text-ink-3">Volta {formatDue(item.record.snoozed_until!)}</span>
                        </span>
                        <Button className="h-8 px-2.5 text-[12px]" disabled={snooze.isPending}
                            onClick={() => snooze.mutate({ kind: item.kind, id: item.record.id, until: null })}>
                            Trazer de volta
                        </Button>
                    </li>
                ))}
            </ul>
        </details>
    );
}

function PendingApprovalsView({
    items,
    snoozed = [],
    google,
    loading,
    onOpen,
    onEdit,
    onScan,
    onConnect,
    connecting,
}: {
    items: ApprovalItem[];
    snoozed?: ApprovalItem[];
    google: GoogleStatus | undefined;
    loading: boolean;
    onOpen: (item: ApprovalItem) => void;
    onEdit: (item: ApprovalItem) => void;
    onScan: () => void;
    onConnect: () => void;
    connecting: boolean;
}) {
    if (loading) {
        return (
            <div className="space-y-3 p-3">
                {[0, 1].map((key) => (
                    <div
                        key={key}
                        className="space-y-3 rounded-card border border-line bg-surface p-4"
                    >
                        <Skeleton className="h-3 w-32" />
                        <Skeleton className="h-4 w-4/5" />
                        <Skeleton className="h-3 w-3/5" />
                        <Skeleton className="h-9 w-full rounded-control" />
                    </div>
                ))}
            </div>
        );
    }

    if (!items.length) {
        const connected = google?.connected;
        return (
            <div className="flex flex-col items-start gap-3 px-5 py-8">
                <span className="grid size-11 place-items-center rounded-card bg-ok-soft text-ok">
                    <CheckCircleIcon size={24} weight="fill" />
                </span>
                <div>
                    <h2 className="text-[15px] font-semibold">Nada aguardando aprovação</h2>
                    <p className="mt-1 max-w-[34ch] text-[13px] leading-relaxed text-ink-3">
                        {connected
                            ? "Varra seus e-mails para a EunomIA procurar reuniões e prazos novos."
                            : "Conecte sua conta Google para a EunomIA procurar reuniões e prazos nos seus e-mails."}
                    </p>
                </div>
                {connected ? (
                    <Button variant="secondary" onClick={onScan}>
                        <EnvelopeSimpleIcon size={16} />
                        Varrer e-mails
                    </Button>
                ) : (
                    <Button variant="primary" onClick={onConnect} disabled={connecting}>
                        <GoogleLogoIcon size={16} weight="bold" />
                        {connecting ? "Aguardando autorização..." : "Conectar Google"}
                    </Button>
                )}
                <div className="w-full"><SnoozedList items={snoozed} /></div>
            </div>
        );
    }

    return (
        <div className="p-3">
            <SectionTitle
                aside={
                    <span className="text-[12px] text-ink-3 tabular-nums">
                        {plural(items.length, "item", "itens")}
                    </span>
                }
            >
                Aguardando sua aprovação
            </SectionTitle>
            <ul className="space-y-3">
                <AnimatePresence initial={false} mode="popLayout">
                    {items.map((item) => (
                        <motion.li
                            key={item.record.id}
                            layout
                            initial={{ opacity: 0, y: 12 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, scale: 0.96, transition: { duration: 0.18 } }}
                            transition={{ type: "spring", stiffness: 380, damping: 34 }}
                        >
                            <ApprovalCard
                                item={item}
                                calendarConnected={Boolean(google?.calendar_connected)}
                                tasksConnected={Boolean(google?.tasks_connected)}
                                onOpen={() => onOpen(item)}
                                onEdit={() => onEdit(item)}
                            />
                        </motion.li>
                    ))}
                </AnimatePresence>
            </ul>
            <SnoozedList items={snoozed} />
        </div>
    );
}

export type ApprovalFilter = "pending" | "conflicts" | "history";

type ApprovalsProps = ComponentProps<typeof PendingApprovalsView> & {
    filter: ApprovalFilter;
    onFilter: (filter: ApprovalFilter) => void;
    conflicts: Meeting[];
    history: ApprovalItem[];
};

export function ApprovalsView({ filter, onFilter, conflicts, history, ...pending }: ApprovalsProps) {
    const filters = [
        { id: "pending", label: "Pendências", icon: ChecksIcon, count: pending.items.length },
        { id: "conflicts", label: "Conflitos", icon: CalendarXIcon, count: conflicts.length },
        { id: "history", label: "Histórico", icon: ClockCounterClockwiseIcon, count: 0 },
    ] as const;

    return (
        <div>
            <div className="approval-filters-responsive">
            <div role="group" aria-label="Filtrar aprovações" className="flex gap-1.5 px-3 pt-3">
                {filters.map(({ id, label, icon: Icon, count }) => (
                    <button
                        key={id}
                        type="button"
                        aria-pressed={filter === id}
                        onClick={() => onFilter(id)}
                        className={cn(
                            "inline-flex min-h-8 min-w-0 flex-auto items-center justify-center gap-1.5 whitespace-nowrap rounded-full px-2 py-1.5 text-[12px] font-medium transition-colors",
                            filter === id ? "bg-ink text-surface" : "bg-surface text-ink-2 ring-1 ring-line hover:text-ink",
                        )}
                    >
                        <Icon size={16} aria-hidden className="shrink-0 max-[380px]:hidden" />
                        <span className="truncate">{label}</span>
                        {count > 0 && <span className="tabular-nums">{count}</span>}
                    </button>
                ))}
            </div>
            </div>
            {filter === "pending" ? <PendingApprovalsView {...pending} /> : (
                <AgendaRecords
                    filter={filter}
                    upcoming={[]}
                    conflicts={conflicts}
                    history={history}
                    loading={pending.loading}
                    onOpen={pending.onOpen}
                />
            )}
        </div>
    );
}
