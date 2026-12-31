// What the panel calls Seneschal's parts: its modules, and what else the health summary names.
import { useI18n } from "vue-i18n";
import type { ModuleOut } from "./api/types";

const CHARACTER = "character.";

/** Where each part is set up or looked at. A module without a page of its own is on Skills. */
const PAGES: Record<string, string> = {
	home_assistant: "/connection",
	rooms: "/devices",
	announcement: "/connection",
	export: "/connection",
	world: "/world",
	speaker_id: "/speech",
	"core.stt.wyoming": "/speech",
	"core.tts.wyoming": "/speech",
	"core.surface.display": "/displays",
	"core.skill.display": "/displays",
	"core.skill.calls": "/calls",
	"core.skill.music_assistant": "/music",
	"core.skill.feedback": "/feedback",
};
/** What only the computer that runs Seneschal can put right. */
const NO_PAGE = new Set(["database", "secrets"]);

export function isCharacter(id: string): boolean {
	return id.startsWith(CHARACTER);
}

/** The page to look at for a part, or null when there is none. */
export function pageOf(id: string, needsSetup = false): string | null {
	if (NO_PAGE.has(id)) return null;
	if (isCharacter(id)) return needsSetup ? "/setup" : "/characters";
	return PAGES[id] ?? `/skills?open=${encodeURIComponent(id)}`;
}

/** What people ask for, rather than what hears, understands and answers them. */
export function isSkill(module: Pick<ModuleOut, "id" | "kinds">): boolean {
	return module.kinds.includes("skill");
}

export function useParts() {
	const { t, te } = useI18n();
	/** A part's name; one the panel does not know, such as an added module, goes by its ID. */
	function partName(id: string): string {
		return te(`parts.${id}.name`) ? t(`parts.${id}.name`) : id;
	}
	/** What a module does, or nothing when the panel does not know. */
	function partDoes(id: string): string {
		return te(`parts.${id}.does`) ? t(`parts.${id}.does`) : "";
	}
	return { partName, partDoes };
}

/** A reason from the core, as a sentence. */
export function sentence(reason: string): string {
	const text = reason.trim();
	if (!text) return "";
	const first = text.charAt(0).toLocaleUpperCase() + text.slice(1);
	return /[.!?]$/.test(first) ? first : `${first}.`;
}
