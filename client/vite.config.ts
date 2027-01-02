import fs from "node:fs";
import path from "node:path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { ROUTES } from "./src/protocol.generated";

/** Optional HTTPS for the Vite dev server. Set ``DECKD_TLS_DIR`` and
 * ``DECKD_TLS_HOST`` to make Vite serve on ``https://`` using a cert
 * provisioned by ``tailscale cert``. Chrome's PWA install prompt only
 * fires on a secure context, so this is the dev-mode path to installable
 * PWAs while keeping HMR alive. */
function readTlsConfig() {
  const dir = process.env.DECKD_TLS_DIR;
  const host = process.env.DECKD_TLS_HOST;
  if (!dir || !host) return undefined;
  const crt = path.join(dir, `${host}.crt`);
  const key = path.join(dir, `${host}.key`);
  if (!fs.existsSync(crt) || !fs.existsSync(key)) return undefined;
  return { cert: fs.readFileSync(crt), key: fs.readFileSync(key) };
}

const daemonUpstream = process.env.DECKD_UPSTREAM ?? "http://127.0.0.1:8865";
const https = readTlsConfig();
const routePrefixes = new Set(Object.values(ROUTES).map((route) => `/${route.split("/")[1]}`));

export default defineConfig({
  // On Pages the client lives at jonocodes.github.io/deckd/demo/client/ (the
  // homepage has /deckd/): scripts/build_pages.sh sets
  // ``VITE_BASE_PATH=/deckd/demo/client/``. Local dev and the daemon-served build
  // leave ``base`` at the default ``/``.
  base: process.env.VITE_BASE_PATH ?? "/",
  plugins: [
    react(),
    {
      name: "keep-mocks-out-of-live-client",
      apply: "build",
      generateBundle(_, bundle) {
        // Follow eager imports only. Gallery and screenshots have their own entries.
        const entry = Object.values(bundle).find(
          (file) => file.type === "chunk" && file.isEntry && /[\\/]index\.html$/.test(file.facadeModuleId ?? ""),
        );
        if (!entry) {
          if (!process.env.VITE_LADLE_APP_ID) this.error("Missing live client entry");
          return;
        }
        const eager = new Set([entry.fileName]);
        for (const name of eager) {
          const chunk = bundle[name];
          if (chunk?.type !== "chunk") continue;
          for (const id of chunk.moduleIds) {
            if (/[\\/]src[\\/](demo\.ts(?:\?|$)|playground[\\/])/.test(id)) {
              this.error(`Live client eagerly imports ${id}`);
            }
          }
          for (const dependency of chunk.imports) eager.add(dependency);
        }
      },
    },
  ],
  server: {
    port: 5173,
    // Match any tailnet hostname so `<host>.<tailnet>.ts.net` isn't rejected.
    allowedHosts: true, // ["lute", "*", ".ts.net"],
    ...(https ? { https } : {}),
    // Same-origin proxy so the client never has to know the daemon's URL:
    // every daemon route's first segment is forwarded to the local daemon.
    // ``changeOrigin: false`` (Vite defaults a string target to ``true``)
    // keeps the browser's Host header, and the browser's Origin is passed
    // through untouched: the daemon refuses a browser request whose Origin
    // doesn't match the Host it was sent to.
    proxy: Object.fromEntries(
      [...routePrefixes].map((prefix) => [
        prefix,
        prefix === ROUTES.WS
          ? { target: daemonUpstream.replace(/^http/, "ws"), ws: true, changeOrigin: false }
          : { target: daemonUpstream, changeOrigin: false },
      ]),
    ),
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    // Two vendor chunks are intentionally large (ADR-0006): ``lucide`` is
    // the whole UI-glyph set, bundled eagerly (~198 KB gzipped); and
    // ``simple-icons`` is the whole brand-logo set (~2.1 MB gzipped) split
    // into its own *lazy* chunk that is only fetched the first time a deck
    // references a brand logo. Name them so the build output is legible, and
    // lift the size warning above them so it stays meaningful signal rather
    // than a permanent false alarm.
    chunkSizeWarningLimit: 6000,
    rolldownOptions: {
      // Multi-page build: ship ``index.html`` (the live client) and
      // ``gallery.html`` (the responsive dev gallery) as separate Vite
      // entries so the deploy serves both. Without explicit inputs Vite
      // only builds ``index.html``.
      //
      // Ladle reuses this vite config but supplies its own stories entry,
      // so guard on ``VITE_LADLE_APP_ID`` (set by the ladle CLI) to avoid
      // clobbering Ladle's input and ending up with 0 stories built.
      ...(process.env.VITE_LADLE_APP_ID
        ? {}
        : { input: ["index.html", "gallery.html", "screenshots.html", "help.html"] }),
      output: {
        codeSplitting: {
          // React in its own chunk, so an entry that renders no icons (the
          // standalone help.html) doesn't preload the glyph set. A group also
          // captures its modules' dependencies, and lucide-react imports
          // React, so react outranks lucide.
          groups: [
            { name: "react", test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/, priority: 3 },
            { name: "simple-icons", test: /node_modules[\\/]simple-icons[\\/]/, priority: 2 },
            { name: "lucide", test: /node_modules[\\/]lucide-react[\\/]/, priority: 1 },
          ],
        },
      },
    },
  },
});
