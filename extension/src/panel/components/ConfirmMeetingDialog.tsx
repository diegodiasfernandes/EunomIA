import { CalendarCheckIcon, PlusIcon, UserPlusIcon, WarningIcon, XIcon } from "@phosphor-icons/react";
import { motion } from "motion/react";
import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { createPortal } from "react-dom";
import { dayLabel, formatTime, meetingEnd } from "../lib/format";
import { useDashboard, type ConfirmOptions } from "../lib/queries";
import type { Meeting, ParticipantCandidate, SlotConflict } from "../lib/types";
import { Button, cn } from "./ui";

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

interface Guest {
    email: string;
    name: string;
    reason: string;
    checked: boolean;
    primary: boolean;
}

function initialGuests(meeting: Meeting, own: Set<string>): Guest[] {
    const seen = new Set<string>();
    const guests: Guest[] = [];
    const push = (email: string, name: string, reason: string, checked: boolean, primary: boolean) => {
        const key = email.trim().toLowerCase();
        if (!key || seen.has(key) || own.has(key)) return;
        seen.add(key);
        guests.push({ email: key, name, reason, checked, primary });
    };
    for (const candidate of meeting.participant_candidates ?? ([] as ParticipantCandidate[])) {
        push(candidate.email, candidate.name, candidate.reason, candidate.suggested, candidate.suggested || candidate.role === "participant");
    }
    for (const email of meeting.participants ?? []) push(email, "", "Participante identificado", true, true);
    return guests;
}

/**
 * EV-03: antes de criar no Google, mostra título, data, horário, conta e convidados.
 * Nada é criado nem enviado até "Confirmar"; "Voltar" fecha sem alterar nada.
 */
export function ConfirmMeetingDialog({
    meeting,
    busy,
    error,
    errorCode = null,
    conflicts = [],
    calendarConnected,
    onBack,
    onConfirm,
}: {
    meeting: Meeting;
    busy: boolean;
    error: string | null;
    errorCode?: string | null;
    conflicts?: SlotConflict[];
    calendarConnected: boolean;
    onBack: () => void;
    onConfirm: (options: ConfirmOptions) => void;
}) {
    const { data } = useDashboard();
    const accounts = useMemo(() => (data?.google.accounts ?? []).map((account) => account.email), [data]);
    const own = useMemo(() => new Set(accounts.map((email) => email.toLowerCase())), [accounts]);
    const [guests, setGuests] = useState<Guest[]>(() => initialGuests(meeting, own));
    const [draft, setDraft] = useState("");
    const [draftError, setDraftError] = useState<string | null>(null);
    const inbox = (meeting.inbox_email || "").split(",").map((email) => email.trim().toLowerCase());
    const originAccount = accounts.find((email) => inbox.includes(email.toLowerCase())) ?? "";
    const explicitAccount = meeting.created_from_chat || meeting.source === "email";
    const [account, setAccount] = useState(() => explicitAccount ? originAccount : accounts[0] ?? "");
    const dialog = useRef<HTMLDivElement>(null);

    useEffect(() => {
        if (originAccount) setAccount((current) => current || originAccount);
    }, [originAccount]);

    useEffect(() => {
        dialog.current?.querySelector<HTMLButtonElement>("[data-back]")?.focus();
    }, []);

    // BUG-01: a agenda é consultada de novo ao confirmar; criar mesmo assim é uma decisão explícita.
    const needsAcknowledgement = errorCode === "calendar_conflict" || errorCode === "availability_unverified";
    const selected = guests.filter((guest) => guest.checked);
    const accountRequired = calendarConnected && accounts.length > 0 && explicitAccount;
    const showAccountPicker = calendarConnected && accounts.length > 0 && (explicitAccount || accounts.length > 1);
    const canConfirm = !accountRequired || Boolean(account);
    const suggested = guests.filter((guest) => guest.primary);
    const others = guests.filter((guest) => !guest.primary);

    function toggle(email: string) {
        setGuests((current) => current.map((guest) => (guest.email === email ? { ...guest, checked: !guest.checked } : guest)));
    }

    function addGuest(event: FormEvent) {
        event.preventDefault();
        const email = draft.trim().toLowerCase();
        if (!EMAIL.test(email)) {
            setDraftError("Digite um e-mail válido.");
            return;
        }
        if (own.has(email)) {
            setDraftError("Essa é uma conta conectada; ela já é a organizadora ou recebe o evento pela agenda.");
            return;
        }
        setGuests((current) =>
            current.some((guest) => guest.email === email)
                ? current.map((guest) => (guest.email === email ? { ...guest, checked: true } : guest))
                : [...current, { email, name: "", reason: "Adicionado por você", checked: true, primary: true }],
        );
        setDraft("");
        setDraftError(null);
    }

    function onKeyDown(event: KeyboardEvent) {
        if (event.key === "Escape" && !busy) {
            event.stopPropagation();
            onBack();
        }
    }

    const start = meeting.starts_at;
    const when = `${dayLabel(start)}, ${meeting.all_day ? "dia inteiro" : `${formatTime(start)} às ${formatTime(meetingEnd(meeting).toISOString())}`}`;

    const guestRow = (guest: Guest) => (
        <li key={guest.email}>
            <label className="flex cursor-pointer items-start gap-2.5 rounded-control px-1.5 py-1.5 hover:bg-sunken">
                <input
                    type="checkbox"
                    checked={guest.checked}
                    onChange={() => toggle(guest.email)}
                    disabled={busy}
                    className="mt-0.5 size-4 accent-[var(--color-accent)]"
                />
                <span className="min-w-0 flex-1">
                    <span className="block truncate text-[13px] font-medium">{guest.name || guest.email}</span>
                    {guest.name && <span className="block truncate text-[12px] text-ink-3">{guest.email}</span>}
                    <span className="block text-[11px] text-ink-3">{guest.reason}</span>
                </span>
            </label>
        </li>
    );

    return createPortal(
        <div className="fixed inset-0 z-[60] grid place-items-center bg-scrim p-3" onKeyDown={onKeyDown}>
            <motion.div
                ref={dialog}
                role="dialog"
                aria-modal="true"
                aria-labelledby="confirm-meeting-title"
                initial={{ opacity: 0, y: 10, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                transition={{ type: "spring", stiffness: 420, damping: 34 }}
                className="flex max-h-[92vh] w-full max-w-md flex-col overflow-hidden rounded-card border border-line bg-surface shadow-card"
            >
                <div className="flex items-start justify-between gap-2 border-b border-line px-4 pt-4 pb-3">
                    <div className="min-w-0">
                        <h2 id="confirm-meeting-title" className="text-[16px] font-semibold">Confirmar reunião</h2>
                        <p className="mt-1 text-[14px] leading-snug font-semibold">{meeting.title}</p>
                        <p className="text-[12.5px] text-ink-3">{when}</p>
                    </div>
                    <button type="button" aria-label="Voltar sem criar" onClick={onBack} disabled={busy}
                        className="grid size-8 shrink-0 place-items-center rounded-control text-ink-3 hover:bg-sunken">
                        <XIcon size={16} />
                    </button>
                </div>

                <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-3">
                    {!calendarConnected && (
                        <p className="flex gap-2 rounded-control bg-warn-soft p-2.5 text-[12px] text-warn">
                            <WarningIcon size={15} className="mt-px shrink-0" />
                            Conecte o Google Calendar para criar o evento e enviar convites. Sem conexão, a reunião é
                            confirmada só na EunomIA.
                        </p>
                    )}
                    {showAccountPicker && (
                        <label className="block">
                            <span className="text-[12px] font-semibold text-ink-2">Selecione a agenda</span>
                            <select
                                value={account}
                                onChange={(event) => setAccount(event.target.value)}
                                disabled={busy}
                                className="mt-1 h-9 w-full rounded-control border border-line-strong bg-surface px-2 text-[13px]"
                            >
                                <option value="" disabled>Selecione o e-mail da agenda</option>
                                {accounts.map((email) => <option key={email} value={email}>{email}</option>)}
                            </select>
                            {!account && <span className="mt-1 block text-[11.5px] text-ink-3">Escolha qual conta Google deve receber esta reunião.</span>}
                        </label>
                    )}

                    <section>
                        <h3 className="text-[12px] font-semibold text-ink-2">Convidados identificados na conversa</h3>
                        {suggested.length ? (
                            <ul className="mt-1.5 space-y-0.5">{suggested.map(guestRow)}</ul>
                        ) : (
                            <p className="mt-1 text-[12.5px] text-ink-3">Nenhum participante identificado.</p>
                        )}
                    </section>

                    {others.length > 0 && (
                        <section>
                            <h3 className="text-[12px] font-semibold text-ink-2">Também na conversa (não convidados por padrão)</h3>
                            <ul className="mt-1.5 space-y-0.5">{others.map(guestRow)}</ul>
                        </section>
                    )}

                    <form onSubmit={addGuest} noValidate className="space-y-1">
                        <label htmlFor="guest-email" className="text-[12px] font-semibold text-ink-2">Adicionar e-mail</label>
                        <div className="flex gap-1.5">
                            <input
                                id="guest-email"
                                type="email"
                                value={draft}
                                onChange={(event) => { setDraft(event.target.value); setDraftError(null); }}
                                placeholder="nome@empresa.com"
                                disabled={busy}
                                className="h-9 min-w-0 flex-1 rounded-control border border-line-strong bg-surface px-2.5 text-[13px]"
                            />
                            <Button type="submit" disabled={busy || !draft.trim()}><PlusIcon size={15} />Adicionar</Button>
                        </div>
                        {draftError && <p role="alert" className="text-[12px] text-danger">{draftError}</p>}
                    </form>

                    {error && needsAcknowledgement ? (
                        <div role="alert" className="rounded-control bg-warn-soft p-2.5 text-[12.5px] text-warn">
                            <p>{error}</p>
                            {conflicts.length > 0 && (
                                <ul className="mt-1.5 space-y-0.5">
                                    {conflicts.map((item, index) => (
                                        <li key={`${item.title}-${index}`}>
                                            {item.title} · {formatTime(item.starts_at)}–{formatTime(item.ends_at)}
                                            {item.certainty === "possible" && item.reason ? ` (${item.reason})` : ""}
                                            {item.account_email ? ` · ${item.account_email}` : ""}
                                        </li>
                                    ))}
                                </ul>
                            )}
                            <p className="mt-1.5">Nada foi criado ainda.</p>
                        </div>
                    ) : error ? (
                        <p role="alert" className="rounded-control bg-danger-soft p-2.5 text-[12.5px] text-danger">
                            {error} Nada foi criado; revise e tente novamente.
                        </p>
                    ) : null}
                </div>

                <div className="border-t border-line px-4 py-3">
                    <p className="mb-2.5 text-[11.5px] text-ink-3">
                        {selected.length
                            ? `${selected.length} ${selected.length === 1 ? "pessoa receberá" : "pessoas receberão"} o convite do Google Calendar após a confirmação.`
                            : "Nenhum convite será enviado."}
                    </p>
                    <div className="flex gap-2">
                        <Button data-back variant="secondary" className="flex-1" onClick={onBack} disabled={busy}>Voltar</Button>
                        <Button
                            variant="primary"
                            className={cn("flex-[1.6]")}
                            disabled={busy || !canConfirm}
                            onClick={() => onConfirm({
                                attendees: selected.map((guest) => guest.email),
                                ...(calendarConnected && account ? { calendar_account: account } : {}),
                                ...(needsAcknowledgement ? { acknowledge_conflicts: true } : {}),
                            })}
                        >
                            {selected.length ? <UserPlusIcon size={16} weight="bold" /> : <CalendarCheckIcon size={16} weight="bold" />}
                            {busy ? "Criando…" : needsAcknowledgement ? "Criar mesmo assim" : selected.length ? "Confirmar e convidar" : "Confirmar sem convidados"}
                        </Button>
                    </div>
                </div>
            </motion.div>
        </div>,
        document.body,
    );
}
