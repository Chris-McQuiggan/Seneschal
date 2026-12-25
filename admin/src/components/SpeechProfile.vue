<script setup lang="ts">
// The setup wizard's speech step (ADR-013 point 4): where speech runs, asked in plain words.
// Seneschal looks for the servers itself, says what it found and what to do about anything
// missing, and saves both server lists in one step; the Speech page stays for fine-tuning.
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	ModuleSettingsOut,
	ProfilePlan,
	ServerInfo,
	SpeechOut,
} from "../api/types";
import { savedSettingsKey } from "../savedSettings";

const props = defineProps<{ haUrl: string }>();
const { t } = useI18n();

type Profile = ProfilePlan["profile"];
type Kind = "stt" | "tts";
const KINDS: Kind[] = ["stt", "tts"];
const PORTS: Record<Kind, number> = { stt: 10300, tts: 10200 };

const profile = ref<Profile>("all_local");
const host = ref("");
const keepLocal = ref(true);
const plan = ref<ProfilePlan | null>(null);
const looking = ref(false);
const saving = ref(false);
/** What saving did for each kind it saved, as message keys; null until saved. */
const saved = ref<Partial<Record<Kind, string>> | null>(null);
/** The servers each kind has now. */
const current = ref<Record<Kind, string[]>>({ stt: [], tts: [] });
const error = ref("");

function haHost(url: string): string {
	try {
		return new URL(url).hostname.replace(/^\[|\]$/g, "");
	} catch {
		return "";
	}
}

watch(
	() => props.haUrl,
	(url) => {
		host.value ||= haHost(url);
	},
	{ immediate: true },
);

// A new answer needs a new look before it can be saved.
watch([profile, host, keepLocal], () => {
	plan.value = null;
	saved.value = null;
});

const canSave = computed(
	() =>
		plan.value !== null &&
		(plan.value.stt.length > 0 || plan.value.tts.length > 0),
);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function describe(info: ServerInfo, kind: Kind): string {
	const program = info[kind]?.[0]?.name ?? "";
	return t("profile.foundAt", { program, uri: info.uri });
}

/** Whether the computer chosen has no server of this kind, even if a fallback does. */
function missing(p: ProfilePlan, kind: Kind): boolean {
	if (p.profile === "all_local") return p[kind].length === 0;
	const host = p.host?.includes(":") ? `[${p.host}]` : p.host;
	return !p[kind].some((i) => i.uri === `tcp://${host}:${PORTS[kind]}`);
}

/** The servers in use now that saving would take out of the list. */
function replaced(p: ProfilePlan, kind: Kind): string[] {
	if (p[kind].length === 0) return [];
	const uris = p[kind].map((i) => i.uri);
	return current.value[kind].filter((uri) => !uris.includes(uri));
}

/** Advice for a kind the chosen computer lacks, in the words of the profile chosen. */
function advice(p: ProfilePlan, kind: Kind): string {
	if (p.profile === "all_local") return t("profile.missingLocal");
	if (p.home_assistant) return t(`profile.missingHa.${kind}`);
	return t(`profile.missingRemote.${kind}`, {
		host: p.host,
		port: PORTS[kind],
	});
}

async function look(): Promise<void> {
	looking.value = true;
	error.value = "";
	saved.value = null;
	plan.value = null;
	try {
		const found = await api<ProfilePlan>("POST", "/speech/profile", {
			profile: profile.value,
			host: profile.value === "remote_speech" ? host.value : "",
			keep_local: keepLocal.value,
		});
		const speech = await api<SpeechOut>("GET", "/speech");
		for (const kind of KINDS)
			current.value[kind] = speech[kind].servers.map((s) => s.uri);
		plan.value = found;
	} catch (err) {
		error.value = message(err);
	} finally {
		looking.value = false;
	}
}

async function save(): Promise<void> {
	const p = plan.value;
	if (p === null) return;
	saving.value = true;
	saved.value = null;
	error.value = "";
	try {
		const done: Partial<Record<Kind, string>> = {};
		const speech = await api<SpeechOut>("GET", "/speech");
		for (const kind of KINDS) {
			const found = p[kind];
			if (found.length === 0) continue; // nothing found: keep what is there
			const path = `/modules/${encodeURIComponent(speech[kind].module)}/settings`;
			const uris = found.map((i) => i.uri);
			const settings = await api<ModuleSettingsOut>("GET", path);
			const out = await api<ModuleSettingsOut>("PUT", path, {
				value: { ...settings.value, servers: uris },
			});
			done[kind] = out.module.running
				? "profile.saved"
				: savedSettingsKey(out.module);
			current.value[kind] = uris;
		}
		saved.value = done;
	} catch (err) {
		error.value = message(err);
	} finally {
		saving.value = false;
	}
}
</script>

<template>
	<v-card class="mb-4" :title="t('profile.title')" data-test="setup-speech">
		<v-card-text>
			<p class="mb-4">{{ t("profile.intro") }}</p>
			<v-radio-group
				v-model="profile"
				:disabled="looking || saving"
				data-test="profile"
				hide-details
			>
				<v-radio value="all_local" data-test="all-local">
					<template #label>
						<div>
							<div class="font-weight-medium">{{ t("profile.allLocal") }}</div>
							<div class="text-body-2">{{ t("profile.allLocalHint") }}</div>
						</div>
					</template>
				</v-radio>
				<v-radio value="remote_speech" class="mt-2" data-test="remote-speech">
					<template #label>
						<div>
							<div class="font-weight-medium">{{ t("profile.remote") }}</div>
							<div class="text-body-2">{{ t("profile.remoteHint") }}</div>
						</div>
					</template>
				</v-radio>
			</v-radio-group>
			<div v-if="profile === 'remote_speech'" class="mt-4 ml-8">
				<v-text-field
					v-model="host"
					:label="t('profile.host')"
					:hint="t('profile.hostHint')"
					persistent-hint
					:disabled="looking || saving"
					data-test="host"
				/>
				<v-checkbox
					v-model="keepLocal"
					:label="t('profile.keepLocal')"
					density="compact"
					hide-details
					:disabled="looking || saving"
					data-test="keep-local"
				/>
				<p class="text-body-2 mt-2">
					{{ t("profile.speakerId") }}
					<router-link to="/general">{{
						t("profile.generalPage")
					}}</router-link>
				</p>
			</div>
			<v-btn
				class="mt-4"
				color="primary"
				:loading="looking"
				:disabled="saving"
				data-test="look"
				@click="look"
			>
				{{ t("profile.look") }}
			</v-btn>

			<v-alert v-if="error" type="error" class="mt-4" :text="error" />

			<div v-if="plan" class="mt-4" data-test="plan">
				<div v-for="kind in KINDS" :key="kind" class="mb-3" :data-kind="kind">
					<h3 class="text-subtitle-1">{{ t(`profile.kind.${kind}`) }}</h3>
					<ol v-if="plan[kind].length > 0" class="ml-6">
						<li v-for="(info, i) in plan[kind]" :key="info.uri">
							{{ describe(info, kind) }}
							<span v-if="i > 0" class="text-medium-emphasis">
								({{ t("profile.fallback") }})
							</span>
						</li>
					</ol>
					<v-alert
						v-if="missing(plan, kind)"
						type="warning"
						variant="tonal"
						density="compact"
						:text="advice(plan, kind)"
						data-test="missing"
					/>
					<p
						v-if="replaced(plan, kind).length > 0"
						class="text-body-2 mt-1"
						data-test="replaced"
					>
						{{
							t("profile.replaced", {
								servers: replaced(plan, kind).join(", "),
							})
						}}
					</p>
					<v-alert
						v-if="saved?.[kind]"
						:type="saved[kind] === 'profile.saved' ? 'success' : 'warning'"
						variant="tonal"
						density="compact"
						class="mt-1"
						:text="t(saved[kind])"
						data-test="saved"
					/>
				</div>
				<v-btn
					color="primary"
					:disabled="!canSave"
					:loading="saving"
					data-test="use"
					@click="save"
				>
					{{ t("profile.use") }}
				</v-btn>
			</div>
			<p class="text-body-2 mt-4">
				{{ t("profile.advanced") }}
				<router-link to="/speech">{{ t("profile.speechPage") }}</router-link>
			</p>
		</v-card-text>
	</v-card>
</template>
