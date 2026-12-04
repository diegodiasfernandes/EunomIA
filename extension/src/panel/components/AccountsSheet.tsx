import { CheckCircleIcon, PlusIcon, SignOutIcon, XIcon } from "@phosphor-icons/react";
import { motion } from "motion/react";
import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { GoogleStatus } from "../lib/types";
import { Button } from "./ui";

export function AccountsSheet({ google, pending, error, onDisconnect, onConnect, onClose }: {
    google: GoogleStatus | undefined;
    pending: boolean;
    error: string | null;
    onDisconnect: (email: string) => void;
    onConnect: () => void;
    onClose: () => void;
}) {
    const [confirmingEmail, setConfirmingEmail] = useState<string | null>(null);
    const dialog = useRef<HTMLElement>(null);
    const close = useRef<HTMLButtonElement>(null);
    useEffect(() => {
        const previous = document.activeElement as HTMLElement | null;
        close.current?.focus();
        return () => previous?.focus();
    }, []);
    useEffect(() => {
        if (confirmingEmail) dialog.current?.querySelector<HTMLButtonElement>("[data-cancel]")?.focus();
    }, [confirmingEmail]);

    function onKeyDown(event: KeyboardEvent) {
        if (event.key === "Escape") { event.stopPropagation(); onClose(); }
        if (event.key !== "Tab") return;
        const buttons = dialog.current?.querySelectorAll<HTMLElement>("button:not(:disabled)");
        const first = buttons?.[0];
        const last = buttons?.[buttons.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
        if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    }

    const accounts = google?.accounts?.length
        ? google.accounts
        : google?.connected && google.email
          ? [{ email: google.email, name: google.name ?? null, connection_id: google.connection_id ?? "", calendar_connected: google.calendar_connected, agenda_connected: Boolean(google.agenda_connected), tasks_connected: google.tasks_connected }]
          : [];
    return (
        <div className="absolute inset-0 z-30 flex flex-col justify-end" onKeyDown={onKeyDown}>
            <motion.button type="button" aria-label="Fechar contas conectadas" tabIndex={-1} onClick={onClose} className="absolute inset-0 cursor-default bg-scrim" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} />
            <motion.section ref={dialog} role="dialog" aria-modal="true" aria-labelledby="accounts-title" className="relative rounded-t-[20px] border-t border-line bg-surface p-4 shadow-sheet" initial={{ y: "100%" }} animate={{ y: 0 }} exit={{ y: "100%" }} transition={{ type: "spring", stiffness: 380, damping: 40 }}>
                <div className="mb-4 flex items-center justify-between gap-2">
                    <h2 id="accounts-title" className="text-[16px] font-semibold">Contas conectadas</h2>
                    <button ref={close} type="button" aria-label="Fechar" onClick={onClose} className="grid size-9 place-items-center rounded-control text-ink-3 hover:bg-sunken"><XIcon size={18} /></button>
                </div>
                {accounts.length ? <>
                    <div className="mb-4 max-h-56 space-y-3 overflow-y-auto border-b border-line pb-4">
                        {accounts.map((account) => {
                            const initial = (account.name || account.email || "G").charAt(0).toUpperCase();
                            return <div key={account.email} className="flex items-center gap-3">
                                <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-full bg-accent text-[17px] font-semibold text-on-accent">{initial}</span>
                                <div className="min-w-0 flex-1"><p className="truncate text-[14px] font-semibold">{account.name || "Conta Google"}</p><p className="break-all text-[12.5px] text-ink-3">{account.email}</p></div>
                                <CheckCircleIcon size={19} className="shrink-0 text-ok" aria-label="Conta conectada" />
                                <Button className="px-2" disabled={pending} onClick={() => setConfirmingEmail(account.email)}><SignOutIcon size={15} />Desconectar</Button>
                            </div>;
                        })}
                    </div>
                    {confirmingEmail ? <div className="space-y-3">
                        <p className="text-[13px] leading-relaxed text-ink-2">Desconectar {confirmingEmail}? As outras contas continuarão conectadas.</p>
                        <div className="flex flex-wrap gap-2"><Button data-cancel disabled={pending} onClick={() => setConfirmingEmail(null)}>Cancelar</Button><Button variant="primary" disabled={pending} onClick={() => onDisconnect(confirmingEmail)}>{pending ? "Desconectando…" : "Confirmar desconexão"}</Button></div>
                    </div> : <Button className="w-full" disabled={pending} onClick={onConnect}><PlusIcon size={16} />Adicionar outra conta Google</Button>}
                    {error && <p role="alert" className="mt-3 rounded-control bg-danger-soft p-3 text-[13px] text-danger">{error}</p>}
                </> : <div className="space-y-3"><p className="text-[13px] text-ink-3">Nenhuma conta Google conectada.</p><Button onClick={onConnect}>Conectar conta Google</Button></div>}
            </motion.section>
        </div>
    );
}
