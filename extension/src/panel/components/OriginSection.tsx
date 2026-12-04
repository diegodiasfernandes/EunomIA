import { ArrowSquareOutIcon, CaretDownIcon, FileIcon, GoogleDriveLogoIcon, PaperclipIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { formatDue } from "../lib/format";
import { useOrigin } from "../lib/queries";
import type { ApprovalItem, RecordOrigin, TimelineEntry } from "../lib/types";
import { Skeleton, cn } from "./ui";

const ACTION_LABEL: Record<TimelineEntry["action"], string> = {
    proposal: "propôs",
    counterproposal: "sugeriu outra opção",
    confirmation: "confirmou",
    reschedule: "remarcou",
    cancellation: "cancelou",
    information: "escreveu",
};

const ACTION_TONE: Record<TimelineEntry["action"], string> = {
    proposal: "bg-accent",
    counterproposal: "bg-[#6b5bb5]",
    confirmation: "bg-ok",
    reschedule: "bg-warn",
    cancellation: "bg-danger",
    information: "bg-ink-3",
};

const ANALYSIS_LABEL: Record<NonNullable<RecordOrigin["attachments"][number]["analysis"]>, string> = {
    analyzed: "Lido pela EunomIA",
    unsupported: "Formato não suportado",
    too_large: "Grande demais para leitura",
    unreadable: "Não foi possível ler",
    skipped_limit: "Não lido (limite por conversa)",
};

const personName = (author: string) => author.replace(/<[^>]+>/, "").replace(/"/g, "").trim() || author;

function safeUrl(url: string | null | undefined) {
    return url && url.startsWith("https://") ? url : null;
}

/** EV-05 + EV-07: como a IA chegou à sugestão, com acesso à conversa e aos anexos de origem. */
export function OriginSection({ item }: { item: ApprovalItem }) {
    const [open, setOpen] = useState(false);
    const enabled = Boolean(item.record.has_origin);
    const origin = useOrigin(item.kind, item.record.id, enabled && open);
    if (!enabled) return null;

    const data = origin.data;
    const gmail = safeUrl(data?.gmail_url);

    return (
        <section className="mt-3 rounded-card border border-line bg-surface">
            <button
                type="button"
                aria-expanded={open}
                onClick={() => setOpen(!open)}
                className="flex w-full items-center justify-between gap-2 px-3.5 py-3 text-left"
            >
                <span>
                    <span className="block text-[13px] font-semibold">Origem da sugestão</span>
                    <span className="block text-[11.5px] text-ink-3">Histórico da conversa, e-mail original e anexos</span>
                </span>
                <CaretDownIcon size={16} className={cn("shrink-0 text-ink-3 transition-transform", open && "rotate-180")} />
            </button>
            {open && (
                <div className="border-t border-line px-3.5 pt-3 pb-3.5">
                    {origin.isPending ? (
                        <div className="space-y-2"><Skeleton className="h-4 w-3/4" /><Skeleton className="h-4 w-1/2" /></div>
                    ) : origin.error ? (
                        <p role="alert" className="text-[12.5px] text-danger">{origin.error.message}</p>
                    ) : data ? (
                        <>
                            {data.timeline.length ? (
                                <ol className="relative space-y-3">
                                    {data.timeline.map((entry, index) => (
                                        <li key={`${entry.message_id}-${index}`} className="relative flex gap-3">
                                            {index < data.timeline.length - 1 && (
                                                <span aria-hidden className="absolute top-4 left-[5px] h-[calc(100%+4px)] w-px bg-line-strong" />
                                            )}
                                            <span aria-hidden className={cn("relative mt-1 size-[11px] shrink-0 rounded-full", ACTION_TONE[entry.action])} />
                                            <div className="min-w-0">
                                                <p className="text-[12.5px] font-semibold">
                                                    {index + 1}. {personName(entry.author)} {ACTION_LABEL[entry.action]}
                                                </p>
                                                {entry.summary && <p className="text-[12px] leading-snug text-ink-2">{entry.summary}</p>}
                                                {entry.received_at && <p className="text-[11px] text-ink-3">{formatDue(entry.received_at)}</p>}
                                            </div>
                                        </li>
                                    ))}
                                </ol>
                            ) : (
                                <p className="text-[12.5px] text-ink-3">As mensagens desta conversa não estão mais disponíveis localmente.</p>
                            )}
                            {data.timeline_source === "messages" && data.timeline.length > 0 && (
                                <p className="mt-2 text-[11px] text-ink-3">
                                    Linha do tempo montada a partir das mensagens. Faça uma nova varredura para a EunomIA resumir a decisão.
                                </p>
                            )}

                            {(data.attachments.length > 0 || data.drive_links.length > 0) && (
                                <div className="mt-3.5 border-t border-line pt-3">
                                    <p className="mb-1.5 flex items-center gap-1.5 text-[12px] font-semibold text-ink-2">
                                        <PaperclipIcon size={14} /> Anexos da conversa
                                    </p>
                                    <ul className="space-y-1.5">
                                        {data.attachments.map((attachment, index) => (
                                            <li key={`${attachment.filename}-${index}`} className="flex items-start gap-2 text-[12.5px]">
                                                <FileIcon size={15} className="mt-0.5 shrink-0 text-ink-3" />
                                                <span className="min-w-0 flex-1">
                                                    {safeUrl(attachment.url) ? (
                                                        <a href={safeUrl(attachment.url)!} target="_blank" rel="noopener noreferrer" className="break-all text-accent-ink underline">
                                                            {attachment.filename}
                                                        </a>
                                                    ) : <span className="break-all">{attachment.filename}</span>}
                                                    <span className="block text-[11px] text-ink-3">
                                                        {attachment.mime_type || "arquivo"}
                                                        {attachment.analysis ? ` · ${ANALYSIS_LABEL[attachment.analysis]}` : ""}
                                                    </span>
                                                </span>
                                            </li>
                                        ))}
                                        {data.drive_links.map((link) => (
                                            <li key={link} className="flex items-start gap-2 text-[12.5px]">
                                                <GoogleDriveLogoIcon size={15} className="mt-0.5 shrink-0 text-ink-3" />
                                                <a href={link} target="_blank" rel="noopener noreferrer" className="min-w-0 break-all text-accent-ink underline">
                                                    {link.replace(/^https:\/\//, "").slice(0, 60)}
                                                </a>
                                            </li>
                                        ))}
                                    </ul>
                                    <p className="mt-1.5 text-[11px] text-ink-3">Os arquivos abrem no Gmail ou Drive com as permissões da sua conta; a EunomIA não guarda cópias.</p>
                                </div>
                            )}

                            {gmail && (
                                <a
                                    href={gmail}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="mt-3.5 inline-flex items-center gap-1.5 rounded-control bg-accent-soft px-3 py-2 text-[12.5px] font-semibold text-accent-ink hover:underline"
                                >
                                    Abrir conversa original no Gmail <ArrowSquareOutIcon size={14} weight="bold" />
                                </a>
                            )}
                        </>
                    ) : null}
                </div>
            )}
        </section>
    );
}
