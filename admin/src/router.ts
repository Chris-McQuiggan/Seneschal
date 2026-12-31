import {
	createRouter,
	createWebHistory,
	START_LOCATION,
	type RouteRecordRaw,
	type Router,
} from "vue-router";
import { browser } from "./navigate";
import { loadSession, session } from "./session";

export const routes: RouteRecordRaw[] = [
	{
		path: "/first-account",
		name: "first-account",
		component: () => import("./views/FirstAccountView.vue"),
		meta: { public: true },
	},
	{
		path: "/sign-in",
		name: "sign-in",
		component: () => import("./views/SignInView.vue"),
		meta: { public: true },
	},
	{
		path: "/",
		name: "overview",
		component: () => import("./views/OverviewView.vue"),
	},
	{
		path: "/setup",
		name: "setup",
		component: () => import("./views/SetupView.vue"),
	},
	{
		path: "/characters",
		name: "characters",
		component: () => import("./views/CharactersView.vue"),
	},
	{
		path: "/characters/:id/responses",
		name: "responses",
		component: () => import("./views/ResponsesView.vue"),
	},
	{
		path: "/devices",
		name: "devices",
		component: () => import("./views/DevicesView.vue"),
	},
	{
		path: "/people",
		name: "people",
		component: () => import("./views/PeopleView.vue"),
	},
	{
		path: "/world",
		name: "world",
		component: () => import("./views/WorldView.vue"),
	},
	{
		path: "/displays",
		name: "displays",
		component: () => import("./views/DisplaysView.vue"),
	},
	{
		path: "/speech",
		name: "speech",
		component: () => import("./views/SpeechView.vue"),
	},
	{
		path: "/phrases",
		name: "phrases",
		component: () => import("./views/PhrasesView.vue"),
	},
	{
		path: "/skills",
		name: "skills",
		component: () => import("./views/SkillsView.vue"),
	},
	{
		path: "/connection",
		name: "connection",
		component: () => import("./views/ConnectionView.vue"),
	},
	{
		path: "/backup",
		name: "backup",
		component: () => import("./views/BackupView.vue"),
	},
	{
		path: "/privacy",
		name: "privacy",
		component: () => import("./views/PrivacyView.vue"),
	},
	// Their names before, for bookmarks.
	{ path: "/modules", redirect: "/skills" },
	{ path: "/general", redirect: "/connection" },
	{
		path: "/accounts",
		name: "accounts",
		component: () => import("./views/AccountsView.vue"),
	},
	{
		path: "/calls",
		name: "calls",
		component: () => import("./views/CallsView.vue"),
	},
	{
		path: "/music",
		name: "music",
		component: () => import("./views/MusicView.vue"),
	},
	{
		path: "/feedback",
		name: "feedback",
		component: () => import("./views/FeedbackView.vue"),
	},
	{
		path: "/traces",
		name: "traces",
		component: () => import("./views/TracesView.vue"),
	},
	{
		path: "/audit",
		name: "audit",
		component: () => import("./views/AuditView.vue"),
	},
	{ path: "/:rest(.*)*", redirect: "/" },
];

/** Where to go after signing in: only a path inside the panel, never another site. */
export function safeNext(target: unknown): string {
	return typeof target === "string" && /^\/(?![/\\])/.test(target)
		? target
		: "/";
}

export function makeRouter(history = createWebHistory()): Router {
	const router = createRouter({ history, routes });
	router.beforeEach(async (to) => {
		if (!session.loaded) await loadSession();
		if (session.needsAccount) {
			return to.name === "first-account" ? true : { name: "first-account" };
		}
		if (to.name === "first-account") return { name: "sign-in" };
		if (!session.account && !to.meta.public) {
			return {
				name: "sign-in",
				query: to.fullPath === "/" ? {} : { next: to.fullPath },
			};
		}
		if (session.account && to.meta.public) return { name: "overview" };
		return true;
	});
	// A page's file is gone once Seneschal is updated while the panel is open: loading the page
	// afresh gets the new panel. Not on the first page, which has just been loaded.
	router.onError((_err, to, from) => {
		if (from !== START_LOCATION) browser.go(to.fullPath);
	});
	return router;
}
