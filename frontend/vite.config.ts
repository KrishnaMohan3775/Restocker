import { fileURLToPath, URL } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

const LOOPBACK = new Set(["localhost", "127.0.0.1", "0.0.0.0", "[::1]"]);

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), "");

  // A production build must call the deployed API over https, never a developer machine.
  if (command === "build" && mode === "production" && env.VITE_ALLOW_LOCAL_API_BUILD !== "true") {
    let problem = "";
    try {
      const url = new URL(env.VITE_API_BASE_URL ?? "");
      if (url.protocol !== "https:") problem = "must use https";
      else if (LOOPBACK.has(url.hostname)) problem = "must not point to localhost";
    } catch {
      problem = "is missing or not a URL";
    }
    if (problem) {
      throw new Error(`VITE_API_BASE_URL ${problem} for a production build (set it in the Vercel project's environment ` +
        "variables). For a local preview build only, set VITE_ALLOW_LOCAL_API_BUILD=true.");
    }
  }

  return {
    plugins: [react(), tailwindcss()],
    resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
    // Compile-time constant: when false, the demo quick-login UI and API call are removed from the bundle.
    define: { __DEMO_QUICK_LOGIN__: JSON.stringify(env.VITE_DEMO_QUICK_LOGIN === "true") },
    server: { host: "127.0.0.1", port: 5173, strictPort: true },
    preview: { host: "127.0.0.1", port: 4173, strictPort: true },
  };
});
