// EV-11: a EunomIA abre no painel lateral do Chrome em qualquer aba, inclusive em páginas
// onde extensões não podem injetar scripts (chrome://, Chrome Web Store). Nada é injetado
// nas páginas: o painel é uma página da própria extensão e continua aberto ao trocar de aba.
chrome.runtime.onInstalled.addListener(() => {
    void chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
});

chrome.runtime.onStartup.addListener(() => {
    void chrome.sidePanel.setPanelBehavior({ openPanelOnActionClick: true });
});
