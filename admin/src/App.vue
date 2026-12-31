<script setup lang="ts">
import {
	mdiAccountMultiple,
	mdiAccountCircle,
	mdiAccountVoice,
	mdiBackupRestore,
	mdiCastle,
	mdiChartTimelineVariant,
	mdiMonitorDashboard,
	mdiHistory,
	mdiHomeImportOutline,
	mdiLanConnect,
	mdiLogout,
	mdiMessageAlert,
	mdiMessageText,
	mdiMicrophone,
	mdiMusic,
	mdiPhoneAlert,
	mdiPuzzle,
	mdiShieldAccount,
	mdiSpeaker,
	mdiViewDashboard,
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

const groups = [
	{
		label: "app.groups.home",
		pages: [
			{ to: "/", icon: mdiViewDashboard, label: "app.nav.overview" },
			{ to: "/setup", icon: mdiHomeImportOutline, label: "app.nav.setup" },
			{ to: "/devices", icon: mdiSpeaker, label: "app.nav.devices" },
			{ to: "/displays", icon: mdiMonitorDashboard, label: "app.nav.displays" },
		],
	},
	{
		label: "app.groups.household",
		pages: [
			{ to: "/people", icon: mdiAccountCircle, label: "app.nav.people" },
			{ to: "/phrases", icon: mdiMessageText, label: "app.nav.phrases" },
			{ to: "/calls", icon: mdiPhoneAlert, label: "app.nav.calls" },
			{ to: "/music", icon: mdiMusic, label: "app.nav.music" },
		],
	},
	{
		label: "app.groups.voice",
		pages: [
			{ to: "/characters", icon: mdiAccountVoice, label: "app.nav.characters" },
			{ to: "/world", icon: mdiCastle, label: "app.nav.world" },
			{ to: "/speech", icon: mdiMicrophone, label: "app.nav.speech" },
			{ to: "/skills", icon: mdiPuzzle, label: "app.nav.skills" },
		],
	},
	{
		label: "app.groups.system",
		pages: [
			{ to: "/connection", icon: mdiLanConnect, label: "app.nav.connection" },
			{ to: "/backup", icon: mdiBackupRestore, label: "app.nav.backup" },
			{ to: "/privacy", icon: mdiShieldAccount, label: "app.nav.privacy" },
			{ to: "/accounts", icon: mdiAccountMultiple, label: "app.nav.accounts" },
			{ to: "/feedback", icon: mdiMessageAlert, label: "app.nav.feedback" },
			{ to: "/traces", icon: mdiChartTimelineVariant, label: "app.nav.traces" },
			{ to: "/audit", icon: mdiHistory, label: "app.nav.audit" },
		],
	},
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
				<v-list
					v-for="group in groups"
					:key="group.label"
					nav
					density="compact"
					role="group"
					:aria-label="t(group.label)"
				>
					<v-list-subheader>{{ t(group.label) }}</v-list-subheader>
					<v-list-item
						v-for="page in group.pages"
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
