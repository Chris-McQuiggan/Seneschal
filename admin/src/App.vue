<script setup lang="ts">
import {
	mdiAccountMultiple,
	mdiAccountCircle,
	mdiAccountVoice,
	mdiCog,
	mdiCastle,
	mdiChartTimelineVariant,
	mdiMonitorDashboard,
	mdiHeartPulse,
	mdiHistory,
	mdiHomeImportOutline,
	mdiLogout,
	mdiMessageAlert,
	mdiMessageText,
	mdiMicrophone,
	mdiMusic,
	mdiPhoneAlert,
	mdiPuzzle,
	mdiSpeaker,
} from "@mdi/js";
import { ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { capture, loadCapture } from "./capture";
import { feedback, loadNewFeedback } from "./feedback";
import { session, signOut } from "./session";

const { t } = useI18n();
const router = useRouter();
const route = useRoute();
const drawer = ref<boolean | null>(null);

const pages = [
	{ to: "/", icon: mdiHeartPulse, label: "app.nav.health" },
	{ to: "/setup", icon: mdiHomeImportOutline, label: "app.nav.setup" },
	{ to: "/characters", icon: mdiAccountVoice, label: "app.nav.characters" },
	{ to: "/devices", icon: mdiSpeaker, label: "app.nav.devices" },
	{ to: "/people", icon: mdiAccountCircle, label: "app.nav.people" },
	{ to: "/world", icon: mdiCastle, label: "app.nav.world" },
	{ to: "/displays", icon: mdiMonitorDashboard, label: "app.nav.displays" },
	{ to: "/speech", icon: mdiMicrophone, label: "app.nav.speech" },
	{ to: "/phrases", icon: mdiMessageText, label: "app.nav.phrases" },
	{ to: "/calls", icon: mdiPhoneAlert, label: "app.nav.calls" },
	{ to: "/music", icon: mdiMusic, label: "app.nav.music" },
	{ to: "/modules", icon: mdiPuzzle, label: "app.nav.modules" },
	{ to: "/general", icon: mdiCog, label: "app.nav.general" },
	{ to: "/accounts", icon: mdiAccountMultiple, label: "app.nav.accounts" },
	{ to: "/feedback", icon: mdiMessageAlert, label: "app.nav.feedback" },
	{ to: "/traces", icon: mdiChartTimelineVariant, label: "app.nav.traces" },
	{ to: "/audit", icon: mdiHistory, label: "app.nav.audit" },
] as const;

// Asked again on every page: another administrator may have turned debug capture on or off, and
// someone may have reported a reply.
watch(
	() => [route.path, session.account?.id],
	() => {
		if (!session.account) return;
		loadCapture().catch(() => undefined);
		loadNewFeedback().catch(() => undefined);
	},
	{ immediate: true },
);

async function leave(): Promise<void> {
	await signOut();
	await router.push({ name: "sign-in" });
}
</script>

<template>
	<v-app>
		<template v-if="session.account">
			<v-app-bar flat border="b">
				<v-app-bar-nav-icon
					:aria-label="t('app.title')"
					@click="drawer = !drawer"
				/>
				<v-app-bar-title>{{ t("app.title") }}</v-app-bar-title>
				<span class="text-body-2 mr-2">{{ session.account.name }}</span>
				<v-btn :prepend-icon="mdiLogout" variant="text" @click="leave">
					{{ t("app.signOut") }}
				</v-btn>
			</v-app-bar>
			<v-navigation-drawer v-model="drawer">
				<v-list nav>
					<v-list-item
						v-for="page in pages"
						:key="page.to"
						:to="page.to"
						:prepend-icon="page.icon"
						:title="t(page.label)"
						exact
					>
						<template v-if="page.to === '/feedback' && feedback.new" #append>
							<v-badge
								inline
								color="primary"
								:content="feedback.new"
								:label="t('feedback.count', { n: feedback.new })"
								data-test="feedback-count"
							/>
						</template>
					</v-list-item>
				</v-list>
			</v-navigation-drawer>
		</template>
		<v-main>
			<v-container class="py-6" max-width="1100">
				<v-alert
					v-if="session.account && capture.settings?.enabled"
					type="warning"
					variant="tonal"
					class="mb-6"
					data-test="capture-warning"
				>
					{{ t("capture.warning", { n: capture.settings.hours }) }}
					<router-link to="/traces">{{ t("capture.warningLink") }}</router-link>
				</v-alert>
				<router-view />
			</v-container>
		</v-main>
	</v-app>
</template>
