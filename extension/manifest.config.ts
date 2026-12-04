import { defineManifest } from "@crxjs/vite-plugin";
import { loadEnv } from "vite";

const CALENDAR_MATCH = "https://calendar.google.com/*";

export default defineManifest(({ mode }) => {
    const env = loadEnv(mode, process.cwd(), "VITE_");
    const apiOrigin = new URL(env.VITE_API_URL || "http://localhost:8000").origin;

    return {
        manifest_version: 3,
        name: "EunomIA",
        description:
            "Assistente de agenda: encontra reuniões e prazos nos seus e-mails e leva o que você aprovar para o Google Calendar.",
        version: "0.1.0",
        icons: {
            16: "icons/icon-16.png",
            32: "icons/icon-32.png",
            48: "icons/icon-48.png",
            128: "icons/icon-128.png",
        },
        // EV-11: painel lateral disponível em qualquer site sem pedir acesso às páginas.
        permissions: ["sidePanel", "storage"],
        host_permissions: [`${apiOrigin}/*`],
        side_panel: { default_path: "src/panel/index.html" },
        action: {
            default_title: "Abrir EunomIA",
            default_icon: { 16: "icons/icon-16.png", 32: "icons/icon-32.png" },
        },
        background: { service_worker: "src/background.ts", type: "module" },
        commands: {
            _execute_action: {
                suggested_key: { default: "Alt+Shift+E" },
                description: "Abrir a EunomIA no painel lateral",
            },
        },
        // O botão flutuante continua como atalho opcional dentro do Google Agenda.
        content_scripts: [
            {
                matches: [CALENDAR_MATCH],
                js: ["src/content/main.ts"],
                run_at: "document_idle",
            },
        ],
        web_accessible_resources: [
            {
                resources: ["src/panel/index.html"],
                matches: [CALENDAR_MATCH],
            },
        ],
    };
});
