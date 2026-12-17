import { createI18n } from "vue-i18n";
import enGB from "./en-GB.json";

export type Messages = typeof enGB;

export function makeI18n() {
	return createI18n<[Messages], "en-GB">({
		legacy: false,
		locale: "en-GB",
		fallbackLocale: "en-GB",
		messages: { "en-GB": enGB },
	});
}
