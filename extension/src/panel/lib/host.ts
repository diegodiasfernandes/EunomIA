// O painel roda apenas no painel lateral do Chrome (BUG-04): sem iframe injetado nas páginas.

// O service worker usa este número para manter o selo certo com o painel fechado (lembretes que vencem,
// varredura automática); ele soma lembretes vencidos e pedidos atrasados como o painel faz.
export const BADGE_APPROVALS_KEY = "eunomia.badge.approvals";

export function notifyPendingCount(count: number, approvals?: number) {
    if (typeof chrome !== "undefined" && chrome.action?.setBadgeText) {
        void chrome.action.setBadgeText({ text: count > 0 ? (count > 99 ? "99+" : String(count)) : "" });
        void chrome.action.setBadgeBackgroundColor?.({ color: "#1a6fe0" });
    }
    if (approvals !== undefined && typeof chrome !== "undefined" && chrome.storage?.local) {
        void chrome.storage.local.set({ [BADGE_APPROVALS_KEY]: approvals });
    }
}

/** Atualiza os dados quando o painel volta a ficar visível (troca de janela ou reabertura). */
export function onPanelVisible(handler: () => void) {
    const listener = () => {
        if (document.visibilityState === "visible") handler();
    };
    document.addEventListener("visibilitychange", listener);
    return () => document.removeEventListener("visibilitychange", listener);
}

export const CAPTURE_KEY = "eunomia.capture";

export interface Capture {
    text: string;
    page: string;
    at: number;
}

/** MEL-12: lê (e consome) o trecho enviado pelo menu de contexto do navegador. */
export async function takeCapture(): Promise<Capture | null> {
    const area = typeof chrome !== "undefined" ? chrome.storage?.session : undefined;
    if (!area) return null;
    const stored = (await area.get(CAPTURE_KEY))[CAPTURE_KEY] as Capture | undefined;
    if (!stored?.text) return null;
    await area.remove(CAPTURE_KEY);
    return stored;
}

export function onCapture(handler: () => void) {
    const area = typeof chrome !== "undefined" ? chrome.storage?.session : undefined;
    if (!area) return () => undefined;
    const listener = (changes: Record<string, chrome.storage.StorageChange>) => {
        if (changes[CAPTURE_KEY]?.newValue) handler();
    };
    area.onChanged.addListener(listener);
    return () => area.onChanged.removeListener(listener);
}

// MEL-16: varredura automática e incremental, feita pelo service worker enquanto o navegador está aberto.
export const AUTO_SCAN_KEY = "eunomia.autoScan";
export const AUTO_SCAN_RESULT_KEY = "eunomia.autoScan.last";
export const AUTO_SCAN_MINUTES = 30;

export interface AutoScanSettings {
    enabled: boolean;
}

export async function readAutoScan(): Promise<AutoScanSettings> {
    const area = typeof chrome !== "undefined" ? chrome.storage?.local : undefined;
    if (!area) return { enabled: false };
    const stored = (await area.get(AUTO_SCAN_KEY))[AUTO_SCAN_KEY] as AutoScanSettings | undefined;
    return { enabled: Boolean(stored?.enabled) };
}

export async function writeAutoScan(enabled: boolean) {
    const area = typeof chrome !== "undefined" ? chrome.storage?.local : undefined;
    if (area) await area.set({ [AUTO_SCAN_KEY]: { enabled } });
}

/** Resultado da última varredura automática, para o painel atualizar os dados quando ela trouxer algo novo. */
export function onAutoScanResult(handler: () => void) {
    const area = typeof chrome !== "undefined" ? chrome.storage?.local : undefined;
    if (!area) return () => undefined;
    const listener = (changes: Record<string, chrome.storage.StorageChange>) => {
        if (changes[AUTO_SCAN_RESULT_KEY]?.newValue) handler();
    };
    area.onChanged.addListener(listener);
    return () => area.onChanged.removeListener(listener);
}
