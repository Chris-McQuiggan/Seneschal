import { createVuetify } from "vuetify";
import { aliases, mdi } from "vuetify/iconsets/mdi-svg";
import "vuetify/styles";

export function makeVuetify() {
	return createVuetify({
		icons: { defaultSet: "mdi", aliases, sets: { mdi } },
		theme: {
			defaultTheme: "system",
			themes: {
				light: {
					dark: false,
					colors: { primary: "#3d5a80", secondary: "#8a6d3b" },
				},
				dark: {
					dark: true,
					colors: { primary: "#98c1d9", secondary: "#e0c38c" },
				},
			},
		},
		defaults: {
			VTextField: { variant: "outlined", density: "comfortable" },
			VCombobox: { variant: "outlined", density: "comfortable" },
			VBtn: { variant: "flat" },
		},
	});
}
