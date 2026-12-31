<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { api } from "../api/client";
import type {
	CharacterResult,
	HaSetupInfo,
	HaSetupRedirect,
	HaSetupStart,
	RemovalResult,
	SetupReport,
} from "../api/types";
import SpeechProfile from "../components/SpeechProfile.vue";
import { browser } from "../navigate";

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const info = ref<HaSetupInfo | null>(null);
const form = ref<HaSetupStart>({
	ha_url: "",
	wyoming_host: "",
	remove: [],
	calendar: false,
});
const error = ref("");
const busy = ref(false);
const finishing = ref(false);
const report = ref<SetupReport | null>(null);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	try {
		info.value = await api<HaSetupInfo>("GET", "/ha-setup");
		form.value = {
			ha_url: info.value.ha_url,
			wyoming_host: info.value.announce_address ?? window.location.hostname,
			remove: info.value.deleted.map((d) => d.id),
			calendar: info.value.calendar ?? false,
		};
	} catch (err) {
		error.value ||= message(err); // keep a failed setup's reason in view
	}
}

async function signIn(): Promise<void> {
	error.value = "";
	busy.value = true;
	try {
		const { authorize_url } = await api<HaSetupRedirect>(
			"POST",
			"/ha-setup/start",
			form.value,
		);
		browser.go(authorize_url);
	} catch (err) {
		error.value = message(err);
		busy.value = false;
	}
}

/** Home Assistant sends the browser back here with the sign-in's code. */
async function finish(code: string, state: string): Promise<void> {
	finishing.value = true;
	await router.replace({ name: "setup" });
	try {
		report.value = await api<SetupReport>("POST", "/ha-setup/finish", {
			code,
			state,
		});
	} catch (err) {
		error.value = message(err);
	} finally {
		finishing.value = false;
	}
}

function entryText(r: CharacterResult): string {
	return t(`setup.entry.${r.entry}`);
}

function removalText(r: RemovalResult): string {
	return `${t("setup.entryWord")}: ${t(`setup.removal.${r.entry}`)}; ${t("setup.pipelineWord")}: ${t(`setup.removal.${r.pipeline}`)}`;
}

function pipelineText(r: CharacterResult): string {
	return t(`setup.pipeline.${r.pipeline}`, { name: r.pipeline_name });
}

onMounted(async () => {
	const { code, state } = route.query;
	if (typeof code === "string" && typeof state === "string") {
		await finish(code, state);
	}
	await load();
});
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("setup.title") }}</h1>
	<SpeechProfile :ha-url="info?.ha_url ?? ''" />
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<v-alert
		v-if="finishing"
		type="info"
		class="mb-4"
		:text="t('setup.finishing')"
	/>

	<v-card v-if="report" class="mb-4" :title="t('setup.report')">
		<v-card-text>
			<v-alert
				v-if="!report.revoked"
				type="warning"
				class="mb-4"
				:text="t('setup.notRevoked')"
			/>
			<v-table density="compact">
				<thead>
					<tr>
						<th>{{ t("setup.character") }}</th>
						<th>{{ t("setup.entryHeading") }}</th>
						<th>{{ t("setup.pipelineHeading") }}</th>
					</tr>
				</thead>
				<tbody>
					<tr
						v-for="r in report.characters"
						:key="r.character_id"
						:data-character="r.character_id"
					>
						<td>{{ r.name }}</td>
						<td>{{ entryText(r) }}</td>
						<td>
							{{ pipelineText(r) }}
							<div v-if="r.problem" class="text-error text-body-2">
								{{ r.problem }}
							</div>
						</td>
					</tr>
				</tbody>
			</v-table>
			<p v-if="report.calendar" class="mt-4" data-calendar>
				{{ t(`setup.calendar.${report.calendar.calendar}`) }}
				<span v-if="report.calendar.problem" class="text-error text-body-2">
					{{ report.calendar.problem }}
				</span>
			</p>
			<template v-if="report.removed && report.removed.length > 0">
				<h2 class="text-subtitle-1 mt-4">{{ t("setup.removedHeading") }}</h2>
				<v-table density="compact">
					<tbody>
						<tr
							v-for="r in report.removed"
							:key="r.character_id"
							:data-removed="r.character_id"
						>
							<td>{{ r.name }}</td>
							<td>
								{{ removalText(r) }}
								<div v-if="r.problem" class="text-error text-body-2">
									{{ r.problem }}
								</div>
							</td>
						</tr>
					</tbody>
				</v-table>
			</template>
		</v-card-text>
	</v-card>

	<v-card v-if="info" :title="t('setup.haTitle')">
		<v-card-text>
			<p class="mb-4">{{ t("setup.haIntro") }}</p>
			<v-table density="compact" class="mb-4">
				<thead>
					<tr>
						<th>{{ t("setup.character") }}</th>
						<th>{{ t("setup.state") }}</th>
					</tr>
				</thead>
				<tbody>
					<tr v-for="c in info.characters" :key="c.id" :data-character="c.id">
						<td>{{ c.name }}</td>
						<td>
							<span v-if="c.problems.length === 0">{{ t("setup.ready") }}</span>
							<div v-for="p in c.problems" :key="p" class="text-body-2">
								{{ p }}
							</div>
						</td>
					</tr>
				</tbody>
			</v-table>
			<template v-if="info.deleted.length > 0">
				<h2 class="text-subtitle-1">{{ t("setup.deletedTitle") }}</h2>
				<p class="text-body-2 mb-2">{{ t("setup.deletedIntro") }}</p>
				<v-checkbox
					v-for="d in info.deleted"
					:key="d.id"
					v-model="form.remove"
					:value="d.id"
					:label="
						d.pipeline ? t('setup.deletedPipeline', { name: d.name }) : d.name
					"
					density="compact"
					hide-details
					:data-deleted="d.id"
				/>
			</template>
			<v-form class="mt-4" @submit.prevent="signIn">
				<v-text-field
					v-model="form.ha_url"
					:label="t('setup.haUrl')"
					:hint="t('setup.haUrlHint')"
					persistent-hint
					class="mb-2"
				/>
				<v-text-field
					v-model="form.wyoming_host"
					:label="t('setup.host')"
					:hint="t('setup.hostHint')"
					persistent-hint
					class="mb-4"
				/>
				<v-checkbox
					v-if="info.calendar"
					v-model="form.calendar"
					:label="t('setup.calendar.make')"
					:hint="t('setup.calendar.hint')"
					persistent-hint
					density="compact"
					class="mb-4"
					data-make-calendar
				/>
				<v-btn type="submit" color="primary" :loading="busy">
					{{ t("setup.signIn") }}
				</v-btn>
			</v-form>
		</v-card-text>
	</v-card>

	<v-expansion-panels v-if="info" class="mt-4">
		<v-expansion-panel :title="t('setup.byHand')">
			<v-expansion-panel-text>
				<p class="mb-2">{{ t("setup.byHandIntro") }}</p>
				<div
					v-for="c in info.characters"
					:key="c.id"
					class="mb-4"
					:data-steps="c.id"
				>
					<h2 class="text-subtitle-1 font-weight-bold">{{ c.name }}</h2>
					<ol class="ml-6">
						<li>
							{{
								t("setup.stepEntry", {
									name: c.stt_name,
									host: form.wyoming_host,
									port: c.port,
								})
							}}
						</li>
						<li>{{ t("setup.stepPipeline", { name: c.pipeline_name }) }}</li>
						<li>{{ t("setup.stepLanguage", { language: c.language }) }}</li>
						<li>{{ t("setup.stepAgent", { name: c.agent_name }) }}</li>
						<li>{{ t("setup.stepStt", { name: c.stt_name }) }}</li>
						<li>
							{{ t("setup.stepTts", { name: c.tts_name, voice: c.voice }) }}
						</li>
						<li>{{ t("setup.stepLocal") }}</li>
					</ol>
				</div>
			</v-expansion-panel-text>
		</v-expansion-panel>
	</v-expansion-panels>
</template>
