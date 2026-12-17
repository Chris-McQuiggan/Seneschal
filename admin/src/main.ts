import { createApp } from "vue";
import App from "./App.vue";
import { makeI18n } from "./i18n";
import { makeVuetify } from "./plugins/vuetify";
import { makeRouter } from "./router";

createApp(App)
	.use(makeVuetify())
	.use(makeI18n())
	.use(makeRouter())
	.mount("#app");
