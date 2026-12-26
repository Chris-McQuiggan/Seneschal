<script setup lang="ts">
import { mdiArrowDown, mdiArrowUp, mdiDelete } from "@mdi/js";
import { computed, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { api, ApiError } from "../api/client";
import type {
	ModuleSettingsOut,
	ServerInfo,
	SpeechKindOut,
	TranscriptionTest,
} from "../api/types";
import { savedSettingsKey } from "../savedSettings";

const props = defineProps<{ kind: "stt" | "tts"; speech: SpeechKindOut }>();
const emit = defineEmits<{ saved: [] }>();

const { t } = useI18n();
const servers = ref<string[]>([]);
const adding = ref("");
const busy = ref(false);
const error = ref("");
/** What saving did; empty until the servers are saved. */
const saved = ref("");
/** What each server said of itself when checked, by URI. */
const infos = ref<Record<string, ServerInfo>>({});
const checking = ref<Set<string>>(new Set());
/** What each speech-to-text server heard when tested, by URI. */
const tests = ref<Record<string, TranscriptionTest>>({});
const testing = ref<Set<string>>(new Set());

const URI = /^tcp:\/\/([^\s/:[\]]+|\[[0-9a-fA-F:.]+\]):\d{1,5}$/;

/** Only a change to the saved servers replaces the list: saving the other kind reloads the page's
 * data, and must not drop what is unsaved here. */
watch(
	() => props.speech.servers.map((s) => s.uri).join("\n"),
	() => {
		servers.value = props.speech.servers.map((s) => s.uri);
	},
	{ immediate: true },
);

const changed = computed(
	() =>
		servers.value.join("\n") !==
		props.speech.servers.map((s) => s.uri).join("\n"),
);

function answered(uri: string): boolean | null {
	const found = props.speech.servers.find((s) => s.uri === uri);
	return found ? found.answered : null;
}

function move(index: number, by: number): void {
	const next = [...servers.value];
	const [item] = next.splice(index, 1);
	if (item === undefined) return;
	next.splice(index + by, 0, item);
	servers.value = next;
}

function remove(index: number): void {
	servers.value = servers.value.filter((_, i) => i !== index);
}

function uriRule(value: string): true | string {
	return !value.trim() || URI.test(value.trim()) || t("speech.uriInvalid");
}

function addServer(uri: string): void {
	if (!servers.value.includes(uri)) servers.value = [...servers.value, uri];
}

function add(): void {
	const uri = adding.value.trim();
	if (!URI.test(uri)) return;
	addServer(uri);
	adding.value = "";
}

/** For a server found on the LAN; it is saved with the others. */
defineExpose({ addServer, servers });

/** What a server offers of this kind: programs, languages and how many models or voices. */
function offers(info: ServerInfo): string {
	const programs = props.kind === "stt" ? info.stt : info.tts;
	if (!programs?.length) return t(`speech.offersNone.${props.kind}`);
	return programs
		.map((p) =>
			t(`speech.offers.${props.kind}`, {
				name: p.name,
				version: p.version ?? "",
				count: p.count,
				installed: p.installed,
				languages: p.languages.join(", ") || "-",
			}),
		)
		.join("; ");
}

async function check(uri: string): Promise<void> {
	checking.value = new Set([...checking.value, uri]);
	try {
		const info = await api<ServerInfo>("POST", "/speech/describe", { uri });
		infos.value = { ...infos.value, [uri]: info };
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		const next = new Set(checking.value);
		next.delete(uri);
		checking.value = next;
	}
}

function heard(test: TranscriptionTest): string {
	if (test.heard === null || test.heard === undefined) {
		return t("speech.testFailed", { problem: test.problem });
	}
	const { said, heard, ms } = test;
	if (test.correct) return t("speech.testCorrect", { heard, ms });
	return t(heard ? "speech.testWrong" : "speech.testNothing", {
		said,
		heard,
		ms,
	});
}

async function test(uri: string): Promise<void> {
	testing.value = new Set([...testing.value, uri]);
	error.value = "";
	try {
		const found = await api<TranscriptionTest>("POST", "/speech/test", { uri });
		tests.value = { ...tests.value, [uri]: found };
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		const next = new Set(testing.value);
		next.delete(uri);
		testing.value = next;
	}
}

async function save(): Promise<void> {
	busy.value = true;
	saved.value = "";
	error.value = "";
	const path = `/modules/${encodeURIComponent(props.speech.module)}/settings`;
	try {
		const current = await api<ModuleSettingsOut>("GET", path);
		const out = await api<ModuleSettingsOut>("PUT", path, {
			value: { ...current.value, servers: servers.value },
		});
		saved.value = t(savedSettingsKey(out.module));
		emit("saved");
	} catch (err) {
		const problems = err instanceof ApiError ? err.problems : [];
		error.value = [
			err instanceof Error ? err.message : String(err),
			...problems.map((p) => p.message),
		].join(" ");
	} finally {
		busy.value = false;
	}
}
</script>

<template>
	<v-card class="mb-4" :data-test="`speech-${kind}`">
		<v-card-title class="d-flex align-center flex-wrap ga-2">
			{{ t(`speech.${kind}`) }}
			<code class="text-body-2">{{ speech.module }}</code>
			<v-spacer />
			<v-chip
				v-if="speech.health"
				:color="
					{ ok: 'success', degraded: 'warning', down: 'error' }[
						speech.health.state
					]
				"
				size="small"
				label
				>{{ t(`health.state.${speech.health.state}`) }}</v-chip
			>
			<v-chip v-else size="small" label>{{
				speech.installed ? t("modules.off") : t("speech.notInstalled")
			}}</v-chip>
		</v-card-title>
		<v-card-text>
			<p v-if="speech.health?.reason" class="mb-2">
				{{ speech.health.reason }}
			</p>
			<p class="text-body-2 mb-2">
				{{ t(`speech.order.${kind}`) }}
				<router-link :to="{ name: 'modules' }">{{
					t("speech.otherSettings")
				}}</router-link>
			</p>
			<p v-if="kind === 'stt' && servers.length" class="text-body-2 mb-2">
				{{ t("speech.testIntro") }}
			</p>
			<p v-if="!servers.length" class="mb-2" data-test="no-servers">
				{{ t("speech.noServers") }}
			</p>
			<v-list density="compact">
				<v-list-item
					v-for="(uri, i) in servers"
					:key="uri"
					data-test="server"
					:data-uri="uri"
				>
					<v-list-item-title class="d-flex align-center flex-wrap ga-2">
						<span class="text-medium-emphasis">{{ i + 1 }}.</span>
						<code>{{ uri }}</code>
						<v-chip
							v-if="answered(uri) === false"
							color="error"
							size="x-small"
							label
							>{{ t("speech.failed") }}</v-chip
						>
						<v-chip v-else-if="answered(uri) === null" size="x-small" label>{{
							t("speech.unsaved")
						}}</v-chip>
					</v-list-item-title>
					<v-list-item-subtitle v-if="infos[uri]" data-test="offers">
						{{
							infos[uri].reachable
								? offers(infos[uri])
								: t("speech.unreachable", { problem: infos[uri].problem })
						}}
					</v-list-item-subtitle>
					<v-list-item-subtitle
						v-if="tests[uri]"
						role="status"
						data-test="heard"
					>
						{{ heard(tests[uri]) }}
					</v-list-item-subtitle>
					<template #append>
						<v-btn
							v-if="kind === 'stt'"
							size="small"
							variant="text"
							:loading="testing.has(uri)"
							data-test="test"
							@click="test(uri)"
							>{{ t("speech.test") }}</v-btn
						>
						<v-btn
							size="small"
							variant="text"
							:loading="checking.has(uri)"
							data-test="check"
							@click="check(uri)"
							>{{ t("speech.check") }}</v-btn
						>
						<v-btn
							:icon="mdiArrowUp"
							size="small"
							variant="text"
							:disabled="i === 0"
							:aria-label="t('speech.up')"
							data-test="up"
							@click="move(i, -1)"
						/>
						<v-btn
							:icon="mdiArrowDown"
							size="small"
							variant="text"
							:disabled="i === servers.length - 1"
							:aria-label="t('speech.down')"
							data-test="down"
							@click="move(i, 1)"
						/>
						<v-btn
							:icon="mdiDelete"
							size="small"
							variant="text"
							:aria-label="t('speech.remove')"
							data-test="remove"
							@click="remove(i)"
						/>
					</template>
				</v-list-item>
			</v-list>
			<form class="d-flex align-start ga-2 mt-2" @submit.prevent="add">
				<v-text-field
					v-model="adding"
					:label="t('speech.add')"
					placeholder="tcp://host:port"
					:rules="[uriRule]"
					density="compact"
					data-test="add-uri"
				/>
				<v-btn type="submit" data-test="add">{{ t("common.add") }}</v-btn>
			</form>
			<v-alert
				v-if="error"
				type="error"
				density="compact"
				class="mb-2"
				:text="error"
			/>
			<div class="d-flex align-center ga-2">
				<v-btn
					color="primary"
					:disabled="!changed || !speech.installed"
					:loading="busy"
					data-test="save-servers"
					@click="save"
					>{{ t("common.save") }}</v-btn
				>
				<span v-if="saved && !changed" class="text-body-2" data-test="saved">{{
					saved
				}}</span>
			</div>
		</v-card-text>
	</v-card>
</template>
