import { BellRingingIcon, CheckIcon, XIcon } from "@phosphor-icons/react";
import { motion } from "motion/react";
import { useEffect } from "react";

interface AudioContextWindow extends Window {
    webkitAudioContext?: typeof AudioContext;
}

function playNotificationTone() {
    try {
        const AudioContextCtor = window.AudioContext ?? (window as AudioContextWindow).webkitAudioContext;
        if (!AudioContextCtor) return;
        const context = new AudioContextCtor();
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        const now = context.currentTime;
        oscillator.type = "sine";
        oscillator.frequency.setValueAtTime(880, now);
        oscillator.frequency.exponentialRampToValueAtTime(660, now + 0.16);
        gain.gain.setValueAtTime(0.0001, now);
        gain.gain.exponentialRampToValueAtTime(0.045, now + 0.018);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + 0.2);
        oscillator.connect(gain);
        gain.connect(context.destination);
        oscillator.start(now);
        oscillator.stop(now + 0.21);
        oscillator.addEventListener("ended", () => void context.close(), { once: true });
        void context.resume().catch(() => undefined);
    } catch {
        // Audio feedback is optional; the visual notice remains available.
    }
}

export function MeetingNotice({
    count,
    onReview,
    onClose,
}: {
    count: number;
    onReview: () => void;
    onClose: () => void;
}) {
    useEffect(() => {
        playNotificationTone();
        const timer = window.setTimeout(onClose, 15_000);
        return () => window.clearTimeout(timer);
    }, [onClose]);

    return (
        <motion.div
            role="status"
            aria-live="polite"
            initial={{ opacity: 0, y: -8, scale: 0.98 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -5, scale: 0.98 }}
            transition={{ type: "spring", stiffness: 420, damping: 32 }}
            className="mx-3 mb-2 flex items-center gap-2.5 rounded-card border border-accent/25 bg-accent-soft px-3 py-2.5 shadow-card"
        >
            <span className="grid size-8 shrink-0 place-items-center rounded-control bg-accent text-on-accent">
                <BellRingingIcon size={17} weight="fill" />
            </span>
            <button type="button" onClick={onReview} className="min-w-0 flex-1 text-left">
                <span className="block text-[13px] font-semibold text-ink">
                    {count === 1 ? "Nova reunião encontrada" : `${count} novas reuniões encontradas`}
                </span>
                <span className="mt-0.5 block truncate text-[11.5px] text-ink-2">
                    Toque para revisar em Aprovações.
                </span>
            </button>
            <CheckIcon size={16} className="shrink-0 text-accent" aria-hidden="true" />
            <button
                type="button"
                aria-label="Fechar notificação"
                onClick={onClose}
                className="grid size-7 shrink-0 place-items-center rounded-control text-ink-3 hover:bg-surface/70 hover:text-ink"
            >
                <XIcon size={15} />
            </button>
        </motion.div>
    );
}
