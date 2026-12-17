import { crx } from "@crxjs/vite-plugin";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import manifest from "./manifest.config.ts";

export default defineConfig({
    plugins: [react(), tailwindcss(), crx({ manifest })],
    build: {
        // Loaded from the unpacked extension on disk, not over the network.
        chunkSizeWarningLimit: 800,
        rolldownOptions: {
            // The side panel and the microphone permission page are separate extension pages and need explicit inputs.
            input: { panel: "src/panel/index.html", permission: "src/permission/index.html" },
        },
    },
    server: {
        port: 5174,
        strictPort: true,
        cors: { origin: [/^chrome-extension:\/\//] },
    },
});
