import { MicrophoneIcon, PaperPlaneRightIcon, StopIcon } from "@phosphor-icons/react";
import { motion } from "motion/react";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type Ref } from "react";
import { useToast } from "./Toast";

type SpeechResult = { isFinal: boolean; 0: { transcript: string } };
type SpeechResultEvent = { results: ArrayLike<SpeechResult> };
type SpeechErrorEvent = { error: string };

interface SpeechRecognitionLike {
    lang: string;
    interimResults: boolean;
    continuous: boolean;
    onresult: ((event: SpeechResultEvent) => void) | null;
    onerror: ((event: SpeechErrorEvent) => void) | null;
    onend: (() => void) | null;
    start: () => void;
    stop: () => void;
    abort: () => void;
}

interface SpeechRecognitionWindow extends Window {
    SpeechRecognition?: new () => SpeechRecognitionLike;
    webkitSpeechRecognition?: new () => SpeechRecognitionLike;
}

export function Composer({
    value,
    onChange,
    onSend,
    busy,
    inputRef,
}: {
    value: string;
    onChange: (value: string) => void;
    onSend: (text: string) => void;
    busy: boolean;
    inputRef: Ref<HTMLTextAreaElement>;
}) {
    const toast = useToast();
    const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
    const [listening, setListening] = useState(false);
    const [showMicrophoneSettings, setShowMicrophoneSettings] = useState(false);
    const canSend = Boolean(value.trim()) && !busy && !listening;

    useEffect(
        () => () => recognitionRef.current?.abort(),
        [],
    );

    function send() {
        if (canSend) onSend(value.trim());
    }

    function onSubmit(event: FormEvent) {
        event.preventDefault();
        send();
    }

    function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
        if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault();
            send();
        }
    }

    function toggleListening() {
        if (recognitionRef.current) {
            recognitionRef.current.stop();
            return;
        }

        setShowMicrophoneSettings(false);
        const speechWindow = window as SpeechRecognitionWindow;
        const SpeechRecognition =
            speechWindow.SpeechRecognition ?? speechWindow.webkitSpeechRecognition;
        if (!SpeechRecognition) {
            toast("info", "Seu navegador não oferece suporte à transcrição de voz.");
            return;
        }

        const recognition = new SpeechRecognition();
        const startingText = value.trim();
        recognition.lang = "pt-BR";
        recognition.continuous = true;
        recognition.interimResults = true;
        recognition.onresult = (event) => {
            const finalParts: string[] = [];
            const interimParts: string[] = [];
            for (let index = 0; index < event.results.length; index++) {
                const result = event.results[index];
                (result.isFinal ? finalParts : interimParts).push(result[0].transcript.trim());
            }
            onChange([startingText, ...finalParts, ...interimParts].filter(Boolean).join(" "));
        };
        recognition.onerror = (event) => {
            setListening(false);
            recognitionRef.current = null;
            if (event.error === "aborted") return;
            if (event.error === "not-allowed" || event.error === "service-not-allowed") {
                setShowMicrophoneSettings(true);
            }
            const messages: Record<string, string> = {
                "not-allowed": "O navegador bloqueou o acesso ao microfone. Confira as permissões abaixo.",
                "service-not-allowed": "O navegador não permitiu usar o serviço de reconhecimento de voz.",
                "no-speech": "Nenhuma fala foi detectada. Tente novamente.",
                "audio-capture": "Não foi possível acessar o microfone.",
                network: "Falha de rede durante a transcrição. Tente novamente.",
            };
            const tone = event.error === "no-speech" ? "info" : "danger";
            toast(tone, messages[event.error] ?? "Não foi possível transcrever a voz.");
        };
        recognition.onend = () => {
            setListening(false);
            recognitionRef.current = null;
        };

        try {
            recognition.start();
            recognitionRef.current = recognition;
            setListening(true);
        } catch (error) {
            toast(
                "danger",
                `Não foi possível iniciar a transcrição: ${error instanceof Error ? error.message : "erro desconhecido"}.`,
            );
        }
    }

    function openMicrophoneSettings() {
        void chrome.tabs
            .create({ url: "chrome://settings/content/microphone" })
            .catch((error: unknown) => {
                toast(
                    "danger",
                    `Não foi possível abrir as configurações do microfone: ${
                        error instanceof Error ? error.message : "erro desconhecido"
                    }.`,
                );
            });
    }

    return (
        <form
            onSubmit={onSubmit}
            className="relative z-10 border-t border-line bg-surface px-3 pt-2.5 pb-3"
        >
            <label htmlFor="composer" className="sr-only">
                Mensagem para a EunomIA
            </label>
            <div className="flex items-end gap-2 rounded-card border border-line-strong bg-surface py-1.5 pr-1.5 pl-3.5 transition-[border-color,box-shadow] focus-within:border-accent focus-within:ring-3 focus-within:ring-accent-soft">
                <textarea
                    id="composer"
                    ref={inputRef}
                    rows={1}
                    value={value}
                    onChange={(event) => onChange(event.target.value)}
                    onKeyDown={onKeyDown}
                    placeholder="Peça para marcar uma reunião ou um prazo"
                    disabled={listening}
                    className="field-sizing-content max-h-28 min-h-9 flex-1 resize-none bg-transparent py-2 text-[13.5px] leading-snug outline-none placeholder:text-ink-3 focus-visible:outline-none"
                />
                <motion.button
                    type="button"
                    whileTap={{ scale: 0.92 }}
                    onClick={toggleListening}
                    disabled={busy}
                    aria-label={listening ? "Parar gravação" : "Transcrever voz"}
                    aria-pressed={listening}
                    title={listening ? "Parar gravação" : "Transcrever voz"}
                    className={`grid size-9 shrink-0 place-items-center rounded-control transition-colors disabled:opacity-35 ${
                        listening
                            ? "bg-danger-soft text-danger"
                            : "text-ink-2 hover:bg-sunken hover:text-ink"
                    }`}
                >
                    {listening ? <StopIcon size={17} weight="fill" /> : <MicrophoneIcon size={17} />}
                </motion.button>
                <motion.button
                    type="submit"
                    whileTap={canSend ? { scale: 0.92 } : undefined}
                    disabled={!canSend}
                    aria-label="Enviar mensagem"
                    className="grid size-9 shrink-0 place-items-center rounded-control bg-accent text-on-accent transition-opacity disabled:opacity-35"
                >
                    <PaperPlaneRightIcon size={17} weight="fill" />
                </motion.button>
            </div>
            {showMicrophoneSettings && (
                <p role="alert" className="mt-2 px-1 text-[12px] leading-relaxed text-ink-3">
                    Confira se o microfone está permitido para o site e recarregue o painel após alterar a permissão.{" "}
                    <a
                        href="chrome://settings/content/microphone"
                        onClick={(event) => {
                            event.preventDefault();
                            openMicrophoneSettings();
                        }}
                        className="font-medium text-accent-ink underline underline-offset-2"
                    >
                        Abrir configurações do microfone
                    </a>
                </p>
            )}
        </form>
    );
}
