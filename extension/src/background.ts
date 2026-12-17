// EV-11: a EunomIA abre no painel lateral do Chrome em qualquer aba, inclusive em páginas
// onde extensões não podem injetar scripts (chrome://, Chrome Web Store). Nada é injetado
// nas páginas: o painel é uma página da própria extensão e continua aberto ao trocar de aba.
const CAPTURE_MENU = "eunomia-capture";
const CAPTURE_KEY = "eunomia.capture";
const CAPTURE_LIMIT = 3500;

function setup() {
    void chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
    // MEL-12: só o texto selecionado é lido, e apenas quando o usuário escolhe a ação no menu.
    chrome.contextMenus.removeAll(() => {
        chrome.contextMenus.create({ id: CAPTURE_MENU, title: "Enviar para EunomIA", contexts: ["selection"] });
    });
}

chrome.runtime.onInstalled.addListener(setup);
chrome.runtime.onStartup.addListener(setup);

chrome.contextMenus.onClicked.addListener((info, tab) => {
    if (info.menuItemId !== CAPTURE_MENU || !info.selectionText) return;
    let page = "";
    try {
        page = info.pageUrl ? new URL(info.pageUrl).hostname : "";
    } catch {
        page = "";
    }
    // O painel precisa abrir dentro do gesto do usuário; o texto é gravado em paralelo.
    if (tab?.windowId !== undefined) void chrome.sidePanel.open({ windowId: tab.windowId });
    void chrome.storage.session.set({
        [CAPTURE_KEY]: { text: info.selectionText.trim().slice(0, CAPTURE_LIMIT), page, at: Date.now() },
    });
});

// MEL-16: varredura automática e incremental. Fica desligada até o usuário ligar no painel;
// só busca o que chegou desde a última varredura de cada conta e tudo continua indo para Aprovações.
const AUTO_SCAN_KEY = "eunomia.autoScan";
const AUTO_SCAN_RESULT_KEY = "eunomia.autoScan.last";
const AUTO_SCAN_ALARM = "eunomia-auto-scan";
const AUTO_SCAN_MINUTES = 30;
const API_URL = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/$/, "");

async function scheduleAutoScan() {
    const stored = (await chrome.storage.local.get(AUTO_SCAN_KEY))[AUTO_SCAN_KEY] as { enabled?: boolean } | undefined;
    if (stored?.enabled) {
        const existing = await chrome.alarms.get(AUTO_SCAN_ALARM);
        if (!existing) await chrome.alarms.create(AUTO_SCAN_ALARM, { delayInMinutes: 1, periodInMinutes: AUTO_SCAN_MINUTES });
    } else {
        await chrome.alarms.clear(AUTO_SCAN_ALARM);
    }
}

async function runAutoScan() {
    const stored = (await chrome.storage.local.get(AUTO_SCAN_KEY))[AUTO_SCAN_KEY] as { enabled?: boolean } | undefined;
    if (!stored?.enabled) return;
    let outcome: Record<string, unknown>;
    try {
        const response = await fetch(`${API_URL}/api/integrations/google/sync`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ incremental: true }),
        });
        const body = await response.json().catch(() => ({}));
        outcome = response.ok
            ? { ok: true, pending_items: body.result?.pending_items ?? 0, account_errors: body.result?.account_errors ?? [] }
            : { ok: false, status: response.status, message: typeof body.detail === "string" ? body.detail : "" };
    } catch {
        outcome = { ok: false, status: 0, message: "API indisponível" };
    }
    await chrome.storage.local.set({ [AUTO_SCAN_RESULT_KEY]: { ...outcome, at: Date.now() } });
    // Pendências novas entram no selo mesmo com o painel fechado; ao abrir, o painel recalcula a conta exata.
    const found = outcome.ok ? Number(outcome.pending_items) || 0 : 0;
    if (found) {
        const stored = (await chrome.storage.local.get(BADGE_APPROVALS_KEY))[BADGE_APPROVALS_KEY] as number | undefined;
        await chrome.storage.local.set({ [BADGE_APPROVALS_KEY]: (stored ?? 0) + found });
    }
    await refreshBadge();
}

// Selo do ícone com o painel fechado: lembretes que chegam na hora e pedidos a terceiros que vencem.
// Mesma conta do painel: aprovações pendentes (guardadas por ele) + lembretes vencidos + pedidos atrasados.
const BADGE_ALARM = "eunomia-badge";
const BADGE_APPROVALS_KEY = "eunomia.badge.approvals";

async function refreshBadge() {
    let summary: { reminders_due?: number; followups_overdue?: number };
    try {
        const response = await fetch(`${API_URL}/api/productivity/summary`);
        if (!response.ok) return;
        summary = await response.json();
    } catch {
        return; // API fora do ar: mantém o selo atual
    }
    const approvals = ((await chrome.storage.local.get(BADGE_APPROVALS_KEY))[BADGE_APPROVALS_KEY] as number | undefined) ?? 0;
    const count = approvals + (summary.reminders_due ?? 0) + (summary.followups_overdue ?? 0);
    await chrome.action.setBadgeText({ text: count > 0 ? (count > 99 ? "99+" : String(count)) : "" });
    await chrome.action.setBadgeBackgroundColor({ color: "#1a6fe0" });
}

async function scheduleBadge() {
    if (!(await chrome.alarms.get(BADGE_ALARM))) await chrome.alarms.create(BADGE_ALARM, { delayInMinutes: 1, periodInMinutes: 1 });
    await refreshBadge();
}

chrome.runtime.onInstalled.addListener(() => void scheduleBadge());
chrome.runtime.onStartup.addListener(() => void scheduleBadge());
chrome.alarms.onAlarm.addListener((alarm) => {
    if (alarm.name === BADGE_ALARM) void refreshBadge();
});

chrome.runtime.onInstalled.addListener(() => void scheduleAutoScan());
chrome.runtime.onStartup.addListener(() => void scheduleAutoScan());
chrome.storage.onChanged.addListener((changes, area) => {
    if (area === "local" && changes[AUTO_SCAN_KEY]) void scheduleAutoScan();
});
chrome.alarms.onAlarm.addListener((alarm) => {
    if (alarm.name === AUTO_SCAN_ALARM) void runAutoScan();
});
