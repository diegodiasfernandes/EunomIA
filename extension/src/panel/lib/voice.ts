import { useEffect, useRef, useState } from "react";

/** Reconhecimento de fala do Chrome (Web Speech API). O texto vai para o campo; nada é enviado sozinho. */

interface RecognitionResult {
    readonly isFinal: boolean;
    readonly 0: { transcript: string };
}

interface RecognitionEvent {
    readonly resultIndex: number;
    readonly results: ArrayLike<RecognitionResult>;
}

interface Recognition {
    lang: string;
    interimResults: boolean;
    continuous: boolean;
    maxAlternatives: number;
    onresult: ((event: RecognitionEvent) => void) | null;
    onerror: ((event: { error: string }) => void) | null;
    onend: (() => void) | null;
    start(): void;
    stop(): void;
    abort(): void;
}

type RecognitionConstructor = new () => Recognition;

export type VoiceState = "idle" | "listening" | "unsupported";

const MESSAGES: Record<string, string> = {
    "not-allowed": "O Chrome bloqueou o microfone para a EunomIA.",
    "service-not-allowed": "O Chrome bloqueou o microfone para a EunomIA.",
    "no-speech": "Não ouvi nada. Toque no microfone e fale de novo.",
    "audio-capture": "Nenhum microfone foi encontrado.",
    network: "O reconhecimento de voz precisa de internet. Verifique a conexão.",
    aborted: "",
};

function recognitionConstructor(): RecognitionConstructor | null {
    if (typeof window === "undefined") return null;
    const scope = window as unknown as { SpeechRecognition?: RecognitionConstructor; webkitSpeechRecognition?: RecognitionConstructor };
    return scope.SpeechRecognition ?? scope.webkitSpeechRecognition ?? null;
}

export function useVoiceInput(onText: (text: string, final: boolean) => void) {
    const [state, setState] = useState<VoiceState>(() => (recognitionConstructor() ? "idle" : "unsupported"));
    const [error, setError] = useState<{ code: string; message: string } | null>(null);
    const recognition = useRef<Recognition | null>(null);
    const handler = useRef(onText);
    handler.current = onText;

    useEffect(() => () => recognition.current?.abort(), []);

    function start() {
        const Constructor = recognitionConstructor();
        if (!Constructor) {
            setState("unsupported");
            return;
        }
        setError(null);
        const instance = new Constructor();
        instance.lang = "pt-BR";
        instance.interimResults = true;
        // Ditado contínuo: segue ouvindo entre as pausas até o usuário parar ou enviar.
        instance.continuous = true;
        instance.maxAlternatives = 1;
        instance.onresult = (event) => {
            // event.results traz toda a sessão (trechos finais e o provisório atual); o texto é sempre o completo.
            const parts: string[] = [];
            let final = true;
            for (let index = 0; index < event.results.length; index += 1) {
                const part = event.results[index][0].transcript.trim();
                if (part) parts.push(part);
                final = event.results[index].isFinal;
            }
            handler.current(parts.join(" "), final);
        };
        instance.onerror = (event) => {
            const message = MESSAGES[event.error] ?? "Não foi possível usar o reconhecimento de voz agora.";
            if (message) setError({ code: event.error, message });
        };
        instance.onend = () => {
            setState((current) => (current === "unsupported" ? current : "idle"));
            recognition.current = null;
        };
        recognition.current = instance;
        setState("listening");
        try {
            instance.start();
        } catch {
            setState("idle");
            setError({ code: "start", message: "Não foi possível iniciar o microfone." });
        }
    }

    function stop() {
        recognition.current?.stop();
    }

    return { state, error, start, stop, clearError: () => setError(null) };
}

/** O painel lateral não mostra o pedido de permissão do microfone; uma aba da extensão faz o pedido uma vez. */
export function openMicrophonePermission() {
    if (typeof chrome !== "undefined" && chrome.tabs?.create && chrome.runtime?.getURL) {
        void chrome.tabs.create({ url: chrome.runtime.getURL("src/permission/index.html") });
    }
}
