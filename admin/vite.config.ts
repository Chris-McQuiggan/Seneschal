import { fileURLToPath } from "node:url";
import vue from "@vitejs/plugin-vue";
import vuetify from "vite-plugin-vuetify";
import { defineConfig } from "vitest/config";

// Built into the core's package, which serves it at the origin's root; every route that is not
// a file loads index.html. `pnpm dev` proxies the Admin API to a running core
// (SENESCHAL_ADMIN_DEV_TARGET, default https://localhost:8765).
const target =
	process.env.SENESCHAL_ADMIN_DEV_TARGET ?? "https://localhost:8765";

export default defineConfig({
	base: "/",
	// Vuetify's plugin imports only the components the panel uses (ADR-023 9).
	plugins: [vue(), vuetify({ autoImport: true })],
	build: {
		outDir: fileURLToPath(
			new URL("../server/seneschal/panel", import.meta.url),
		),
		emptyOutDir: true,
		target: "es2022",
	},
	server: {
		port: 5175,
		strictPort: true,
		proxy: {
			// The core checks Origin against its own origin, so the proxy presents that one.
			"/api": {
				target,
				secure: false,
				changeOrigin: true,
				headers: { Origin: target },
			},
		},
	},
	test: {
		environment: "happy-dom",
		setupFiles: ["test/setup.ts"],
		testTimeout: 20_000,
		server: { deps: { inline: ["vuetify"] } },
		coverage: {
			provider: "v8",
			include: ["src/**/*.{ts,vue}"],
			exclude: ["src/main.ts", "src/api/types.ts"],
			thresholds: { statements: 90, lines: 90, functions: 85, branches: 80 },
		},
	},
});
