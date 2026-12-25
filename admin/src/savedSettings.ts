import type { ModuleOut } from "./api/types";

/** The message key that says what saving a module's settings did. */
export function savedSettingsKey(module: ModuleOut): string {
	if (!module.enabled) return "modules.settingsSavedOff";
	return module.running
		? "modules.settingsSaved"
		: "modules.settingsSavedFailed";
}
