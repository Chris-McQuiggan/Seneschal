# Seneschal's admin panel

A Vue 3 and Vuetify single-page app that talks only to the Admin API, built into the core's package
and served by the core over HTTPS ([ADR-014](../docs/adr/ADR-014-admin-panel-and-config.md),
[ADR-023](../docs/adr/ADR-023-admin-access.md)). Node and pnpm are needed only to build it; the
core's image builds it in a stage of its own.

| Command                                                                 | Purpose                                                                     |
| ----------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `pnpm install`                                                          | Install the pinned packages                                                 |
| `pnpm dev`                                                              | Serve the panel with hot reload, proxying the Admin API to a running core   |
| `pnpm build`                                                            | Type-check and build into `server/seneschal/panel/`, which the core serves  |
| `pnpm check`                                                            | Generated types current, ESLint, Prettier, vue-tsc and Vitest with coverage |
| `uv run python scripts/admin_schema.py` (repository root), `pnpm types` | Regenerate `src/api/schema.json` and `src/api/types.ts` from the core       |

`pnpm dev` proxies `/api` to `https://localhost:8765`, or to `SENESCHAL_ADMIN_DEV_TARGET`.

Text from Home Assistant, modules and people is always shown as text: `v-html` is refused by the
lint rules. Messages live in `src/i18n/`, with British English as the default.
