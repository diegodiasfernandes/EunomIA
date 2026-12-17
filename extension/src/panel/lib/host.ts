export function notifyPendingCount(count: number) {
    if (typeof chrome !== "undefined" && chrome.action?.setBadgeText) {
        void chrome.action.setBadgeText({ text: count > 0 ? (count > 99 ? "99+" : String(count)) : "" });
        void chrome.action.setBadgeBackgroundColor?.({ color: "#1a6fe0" });
    }
}
