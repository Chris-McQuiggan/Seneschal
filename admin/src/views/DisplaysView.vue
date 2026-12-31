<script setup lang="ts">
// Display clients (design 12, ADR-009): what each paired client said of itself when it last
// connected, what people call each and where it is, pairing a new one, and revoking one. A new
// pairing's code, which holds its token, is shown once, here.
// A client's voice commands can be switched off for voice, and the delay before it shows the
// assistant speaking set, while it is connected or Seneschal remembers it; a remembered client
// that is offline can be forgotten, and is forgotten after the days the administrator sets.
import { mdiDelete, mdiPencil, mdiRefresh } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	DevicesOut,
	DisplayCreated,
	DisplayMemory,
	DisplayName,
	DisplayOut,
	DisplayPairing,
	DisplayPlace,
	DisplaysOut,
	DisplayVoice,
	NewDisplay,
} from "../api/types";
import { formatInstant } from "../format";

const { t } = useI18n();
const data = ref<DisplaysOut | null>(null);
const name = ref("");
const created = ref<DisplayCreated | null>(null);
/** Home Assistant's satellites and areas, to say where a display is; null while it is away. */
const places = ref<Pick<DevicesOut, "satellites" | "areas"> | null>(null);
/** Where the new display is, as `placeOf` writes it. */
const place = ref("");
/** Seneschal's own address, for the pairing code: the one this page was opened at, unless that is
 * a reverse proxy's. */
const address = ref(window.location.host);
const copied = ref(false);
const canCopy = computed(() => navigator.clipboard !== undefined);
const SATELLITE = "satellite:";
const AREA = "area:";
const placeItems = computed(() => [
	{ title: t("displays.nowhere"), value: "" },
	...(places.value?.satellites ?? []).map((s) => ({
		title: t("displays.satellite", { device: s.name }),
		value: SATELLITE + s.device_id,
	})),
	...(places.value?.areas ?? []).map((a) => ({
		title: t("displays.area", { area: a.name }),
		value: AREA + a.id,
	})),
]);

/** A display's place as one value of the list: its satellite, its area, or neither. */
function placeOf(pairing: DisplayPairing): string {
	if (pairing.satellite_device_id)
		return SATELLITE + pairing.satellite_device_id;
	return pairing.area_id ? AREA + pairing.area_id : "";
}

function placeBody(value: string): DisplayPlace {
	return {
		satellite_device_id: value.startsWith(SATELLITE)
			? value.slice(SATELLITE.length)
			: null,
		area_id: value.startsWith(AREA) ? value.slice(AREA.length) : null,
	};
}

/** The places to choose from for a display, with its own when Home Assistant lacks it. */
function itemsFor(display: DisplayOut): { title: string; value: string }[] {
	const own = placeOf(display.pairing);
	if (placeItems.value.some((i) => i.value === own)) return placeItems.value;
	const { satellite_device_id: device, area_id: area } = display.pairing;
	const title = device
		? t("displays.satelliteGone", { device })
		: t("displays.areaGone", { area: area ?? "" });
	return [{ title, value: own }, ...placeItems.value];
}

async function move(display: DisplayOut, value: string): Promise<void> {
	error.value = "";
	try {
		await api<null>(
			"PUT",
			`/displays/${display.pairing.id}/place`,
			placeBody(value),
		);
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

/** The display being renamed; null while none is. */
const naming = ref<DisplayOut | null>(null);
const newName = ref("");
const nameError = ref("");

function startNaming(display: DisplayOut): void {
	naming.value = display;
	newName.value = display.pairing.name;
	nameError.value = "";
}

async function rename(): Promise<void> {
	if (!naming.value) return;
	const body: DisplayName = { name: newName.value.trim() };
	try {
		await api<null>("PUT", `/displays/${naming.value.pairing.id}/name`, body);
		naming.value = null;
		await load();
	} catch (err) {
		nameError.value = message(err);
	}
}

const error = ref("");
const busy = ref(false);
/** The voice settings being edited, by pairing ID. */
const voice = ref<Record<number, DisplayVoice>>({});
const saving = ref<number | null>(null);
const savedFor = ref<number | null>(null);
/** How long an offline client is remembered: days, or never. */
const forgetDays = ref(30);
const forgetNever = ref(false);
const memorySaved = ref(false);

/** Clients whose voice settings can be changed: those Seneschal can name now. */
const voiced = computed(() =>
	(data.value?.displays ?? []).filter((d) => d.instance !== null),
);

function presence(display: DisplayOut): boolean {
	return (
		display.capabilities.includes("avatar") ||
		display.capabilities.includes("captions") ||
		display.capabilities.includes("media")
	);
}

function toggle(
	display: DisplayOut,
	command: string,
	on: boolean | null,
): void {
	const edit = voice.value[display.pairing.id];
	if (!edit) return;
	const off = new Set(edit.disabled_commands ?? []);
	if (on) off.delete(command);
	else off.add(command);
	edit.disabled_commands = [...off].sort();
}

async function saveVoice(display: DisplayOut): Promise<void> {
	const edit = voice.value[display.pairing.id];
	if (!edit) return;
	saving.value = display.pairing.id;
	savedFor.value = null;
	error.value = "";
	try {
		const body: DisplayVoice = {
			disabled_commands: edit.disabled_commands ?? [],
			speaking_offset_ms: Number(edit.speaking_offset_ms) || 0,
			tell_who: edit.tell_who ?? false,
			captions: edit.captions ?? true,
			reminders: edit.reminders ?? true,
			change_reminders: edit.change_reminders ?? true,
		};
		await api<null>("PUT", `/displays/${display.pairing.id}/voice`, body);
		savedFor.value = display.pairing.id;
		await load(display.pairing.id);
	} catch (err) {
		error.value = message(err);
	} finally {
		saving.value = null;
	}
}

async function copy(code: string): Promise<void> {
	try {
		await navigator.clipboard.writeText(code);
		copied.value = true;
	} catch (err) {
		error.value = message(err);
	}
}

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function state(display: DisplayOut): string {
	if (display.connected)
		return t("displays.connected", {
			since: formatInstant(display.connected_ms ?? 0),
		});
	if (display.refusal)
		return t("displays.refused", { reason: display.refusal });
	if (display.pairing.last_used_ms === null)
		return t("displays.neverConnected");
	return t("displays.notConnected", {
		when: formatInstant(display.pairing.last_used_ms),
	});
}

/** Where a display is, in words, while Home Assistant's names cannot be read to choose from. */
function where(display: DisplayOut): string {
	const { satellite_device_id: device, area_id: area } = display.pairing;
	if (device) return t("displays.satellite", { device });
	return area ? t("displays.area", { area }) : t("displays.nowhere");
}

async function forget(display: DisplayOut): Promise<void> {
	const question = t("displays.confirmForget", { name: display.pairing.name });
	if (!window.confirm(question)) return;
	error.value = "";
	try {
		await api<null>("DELETE", `/displays/${display.pairing.id}/remembered`);
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

function memoryEdited(memory: DisplayMemory): boolean {
	const days = forgetNever.value ? null : Number(forgetDays.value);
	return days !== memory.forget_after_days;
}

async function saveMemory(): Promise<void> {
	error.value = "";
	memorySaved.value = false;
	const body: DisplayMemory = {
		forget_after_days: forgetNever.value ? null : forgetDays.value,
	};
	try {
		await api<null>("PUT", "/displays/memory", body);
		memorySaved.value = true;
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

function voiceOf(display: DisplayOut): DisplayVoice {
	return {
		disabled_commands: [...(display.voice.disabled_commands ?? [])],
		speaking_offset_ms: display.voice.speaking_offset_ms ?? 0,
		tell_who: display.voice.tell_who ?? false,
		captions: display.voice.captions ?? true,
		reminders: display.voice.reminders ?? true,
		change_reminders: display.voice.change_reminders ?? true,
	};
}

/** Whether a client's voice settings were changed here and not saved. */
function edited(display: DisplayOut): boolean {
	const edit = voice.value[display.pairing.id];
	if (!edit) return false;
	const {
		disabled_commands: off,
		speaking_offset_ms: delay,
		tell_who: told,
		captions,
		reminders,
		change_reminders: change,
	} = voiceOf(display);
	return (
		(edit.tell_who ?? false) !== told ||
		(edit.captions ?? true) !== captions ||
		(edit.reminders ?? true) !== reminders ||
		(edit.change_reminders ?? true) !== change ||
		(Number(edit.speaking_offset_ms) || 0) !== delay ||
		[...(edit.disabled_commands ?? [])].sort().join("\n") !==
			[...(off ?? [])].sort().join("\n")
	);
}

/** Reads the clients again, keeping what was changed here and is not yet saved. `saved` is the
 * client whose settings just were, by pairing ID. */
async function load(saved: number | null = null): Promise<void> {
	error.value = "";
	try {
		const out = await api<DisplaysOut>("GET", "/displays");
		const unsaved = new Set(
			(data.value?.displays ?? [])
				.filter((d) => d.pairing.id !== saved && edited(d))
				.map((d) => d.pairing.id),
		);
		if (!data.value || !memoryEdited(data.value.memory)) {
			const days = out.memory.forget_after_days;
			forgetNever.value = days === null;
			forgetDays.value = days ?? 30;
		}
		voice.value = Object.fromEntries(
			out.displays.map((d) => [
				d.pairing.id,
				(unsaved.has(d.pairing.id) && voice.value[d.pairing.id]) || voiceOf(d),
			]),
		);
		data.value = out;
	} catch (err) {
		error.value = message(err);
	}
}

async function pair(): Promise<void> {
	busy.value = true;
	error.value = "";
	const body: NewDisplay = {
		name: name.value.trim(),
		address: address.value.trim() || null,
		...placeBody(place.value),
	};
	try {
		created.value = await api<DisplayCreated>("POST", "/displays", body);
		copied.value = false;
		name.value = "";
		place.value = "";
		await load();
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}

async function revoke(display: DisplayOut): Promise<void> {
	const question = t("displays.confirmRevoke", { name: display.pairing.name });
	if (!window.confirm(question)) return;
	error.value = "";
	try {
		await api<null>("DELETE", `/displays/${display.pairing.id}`);
		if (created.value?.pairing.id === display.pairing.id) created.value = null;
		await load();
	} catch (err) {
		error.value = message(err);
	}
}

onMounted(async () => {
	await load();
	try {
		places.value = await api<DevicesOut>("GET", "/satellites");
	} catch {
		// Home Assistant is away: a display can still be paired, without saying where it is.
	}
});
</script>

<template>
	<div class="d-flex align-center flex-wrap ga-2 mb-4">
		<h1 class="text-h5 mr-auto">{{ t("displays.title") }}</h1>
		<v-btn
			:icon="mdiRefresh"
			:aria-label="t('displays.refresh')"
			variant="text"
			@click="load()"
		/>
	</div>
	<p class="text-body-2 mb-4">{{ t("displays.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="data">
		<v-table v-if="data.displays.length" class="mb-6">
			<thead>
				<tr>
					<th>{{ t("common.name") }}</th>
					<th>{{ t("displays.state") }}</th>
					<th>{{ t("displays.where") }}</th>
					<th>{{ t("displays.capabilities") }}</th>
					<th />
				</tr>
			</thead>
			<tbody>
				<tr
					v-for="display in data.displays"
					:key="display.pairing.id"
					:data-display="display.pairing.id"
				>
					<td>
						{{ display.pairing.name }}
						<div
							v-if="display.instance"
							class="text-caption text-medium-emphasis"
						>
							{{
								[display.instance, display.software].filter(Boolean).join(" · ")
							}}
						</div>
					</td>
					<td
						:class="{ 'text-warning': display.refusal && !display.connected }"
					>
						{{ state(display) }}
					</td>
					<td>
						<v-select
							v-if="places"
							:model-value="placeOf(display.pairing)"
							:items="itemsFor(display)"
							:aria-label="t('displays.where')"
							density="compact"
							variant="plain"
							hide-details
							data-test="where"
							@update:model-value="move(display, $event)"
						/>
						<template v-else>{{ where(display) }}</template>
					</td>
					<td>
						<v-chip
							v-for="capability in display.capabilities"
							:key="capability"
							size="x-small"
							class="mr-1"
							>{{ t(`displays.capability.${capability}`) }}</v-chip
						>
					</td>
					<td class="text-right text-no-wrap">
						<v-btn
							:icon="mdiPencil"
							:aria-label="t('displays.rename')"
							variant="text"
							size="small"
							@click="startNaming(display)"
						/>
						<v-btn
							:icon="mdiDelete"
							:aria-label="t('displays.revoke')"
							variant="text"
							size="small"
							@click="revoke(display)"
						/>
					</td>
				</tr>
			</tbody>
		</v-table>
		<p v-else class="text-body-2 mb-6">{{ t("displays.none") }}</p>

		<v-card
			v-for="display in voiced"
			:key="`voice-${display.pairing.id}`"
			:title="t('displays.voiceTitle', { name: display.pairing.name })"
			class="mb-6"
			:data-voice="display.pairing.id"
		>
			<v-card-text>
				<p class="text-body-2 mb-2">{{ t("displays.voiceIntro") }}</p>
				<v-alert
					v-if="!display.connected && display.last_seen_ms !== null"
					type="info"
					variant="tonal"
					density="compact"
					class="mb-2"
					:text="
						t('displays.remembered', {
							when: formatInstant(display.last_seen_ms ?? 0),
						})
					"
				/>
				<p v-if="!display.commands.length" class="text-body-2">
					{{ t("displays.noCommands") }}
				</p>
				<div
					v-for="command in display.commands"
					:key="command.id"
					class="d-flex align-start ga-4"
					:data-command="command.id"
				>
					<v-switch
						:model-value="
							!voice[display.pairing.id]?.disabled_commands?.includes(
								command.id,
							)
						"
						:label="command.description || command.id"
						color="primary"
						density="compact"
						hide-details
						@update:model-value="toggle(display, command.id, $event)"
					/>
					<div class="text-caption text-medium-emphasis mt-2">
						{{ command.sentences.join(" · ") }}
						<v-chip
							v-if="command.unavailable !== null"
							size="x-small"
							class="ml-1"
							>{{
								t("displays.notNow", { reason: command.unavailable })
							}}</v-chip
						>
						<v-chip v-if="command.person" size="x-small" class="ml-1">{{
							t("displays.usesPerson")
						}}</v-chip>
					</div>
				</div>
				<v-switch
					v-if="
						voice[display.pairing.id] &&
						(display.voice.tell_who || display.commands.some((c) => c.person))
					"
					v-model="voice[display.pairing.id]!.tell_who"
					:label="t('displays.tellWho')"
					:hint="t('displays.tellWhoHint')"
					persistent-hint
					color="primary"
					density="compact"
					class="mt-4"
					data-test="tell-who"
				/>
				<v-switch
					v-if="
						voice[display.pairing.id] &&
						display.capabilities.includes('captions')
					"
					v-model="voice[display.pairing.id]!.captions"
					:label="t('displays.captions')"
					:hint="t('displays.captionsHint')"
					persistent-hint
					color="primary"
					density="compact"
					class="mt-4"
					data-test="captions"
				/>
				<template
					v-if="
						voice[display.pairing.id] &&
						display.capabilities.includes('reminders')
					"
				>
					<v-switch
						v-model="voice[display.pairing.id]!.reminders"
						:label="t('displays.reminders')"
						:hint="t('displays.remindersHint')"
						persistent-hint
						color="primary"
						density="compact"
						class="mt-4"
						data-test="reminders"
					/>
					<v-switch
						v-model="voice[display.pairing.id]!.change_reminders"
						:disabled="!voice[display.pairing.id]!.reminders"
						:label="t('displays.changeReminders')"
						:hint="t('displays.changeRemindersHint')"
						persistent-hint
						color="primary"
						density="compact"
						class="mt-4"
						data-test="change-reminders"
					/>
				</template>
				<v-text-field
					v-if="presence(display) && voice[display.pairing.id]"
					v-model.number="voice[display.pairing.id]!.speaking_offset_ms"
					type="number"
					min="0"
					max="5000"
					:label="t('displays.offset')"
					:hint="t('displays.offsetHint')"
					persistent-hint
					class="mt-4"
					style="max-width: 20rem"
				/>
			</v-card-text>
			<v-card-actions>
				<v-btn
					color="primary"
					:loading="saving === display.pairing.id"
					@click="saveVoice(display)"
					>{{ t("common.save") }}</v-btn
				>
				<span v-if="savedFor === display.pairing.id" class="text-body-2">{{
					t("common.saved")
				}}</span>
				<v-spacer />
				<v-btn
					v-if="!display.connected && display.last_seen_ms !== null"
					variant="text"
					data-test="forget"
					@click="forget(display)"
					>{{ t("displays.forget") }}</v-btn
				>
			</v-card-actions>
		</v-card>

		<v-card :title="t('displays.pairTitle')">
			<v-card-text>
				<v-form @submit.prevent="pair">
					<v-text-field
						v-model="name"
						:label="t('common.name')"
						:hint="t('displays.nameHint')"
						persistent-hint
						maxlength="64"
						class="mb-4"
						data-test="name"
					/>
					<v-select
						v-if="places"
						v-model="place"
						:items="placeItems"
						:label="t('displays.where')"
						:hint="t('displays.placeHint')"
						persistent-hint
						class="mb-4"
						data-test="place"
					/>
					<v-text-field
						v-model="address"
						:label="t('displays.address')"
						:hint="t('displays.addressHint')"
						persistent-hint
						maxlength="255"
						class="mb-4"
						data-test="address"
					/>
					<v-btn
						type="submit"
						color="primary"
						:loading="busy"
						:disabled="!name.trim()"
					>
						{{ t("displays.pair") }}
					</v-btn>
				</v-form>
				<div v-if="created" class="mt-4" data-test="new-display">
					<v-alert
						type="info"
						variant="tonal"
						class="mb-2"
						:text="t('displays.showOnce', { name: created.pairing.name })"
					/>
					<pre
						class="text-body-2 pa-2"
						style="white-space: pre-wrap; word-break: break-all"
						>{{ created.code }}</pre>
					<v-btn v-if="canCopy" variant="text" @click="copy(created.code)">
						{{ copied ? t("displays.copied") : t("displays.copy") }}
					</v-btn>
				</div>
			</v-card-text>
		</v-card>

		<v-card :title="t('displays.memoryTitle')" class="mt-6" data-test="memory">
			<v-card-text>
				<p class="text-body-2 mb-2">{{ t("displays.memoryIntro") }}</p>
				<div class="d-flex align-center flex-wrap ga-4">
					<v-switch
						v-model="forgetNever"
						:label="t('displays.forgetNever')"
						color="primary"
						density="compact"
						hide-details
					/>
					<v-text-field
						v-model.number="forgetDays"
						:disabled="forgetNever"
						type="number"
						min="1"
						max="3650"
						:label="t('displays.forgetAfter')"
						hide-details
						style="max-width: 14rem"
					/>
				</div>
			</v-card-text>
			<v-card-actions>
				<v-btn color="primary" @click="saveMemory">{{
					t("common.save")
				}}</v-btn>
				<span v-if="memorySaved" class="text-body-2">{{
					t("common.saved")
				}}</span>
			</v-card-actions>
		</v-card>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />

	<v-dialog
		:model-value="naming !== null"
		max-width="420"
		@update:model-value="naming = null"
	>
		<v-card :title="t('displays.rename')">
			<v-form data-test="rename" @submit.prevent="rename">
				<v-card-text>
					<v-alert
						v-if="nameError"
						type="error"
						class="mb-4"
						:text="nameError"
					/>
					<v-text-field
						v-model="newName"
						:label="t('common.name')"
						:hint="t('displays.nameHint')"
						persistent-hint
						maxlength="64"
						autofocus
					/>
				</v-card-text>
				<v-card-actions>
					<v-spacer />
					<v-btn @click="naming = null">{{ t("common.cancel") }}</v-btn>
					<v-btn type="submit" color="primary" :disabled="!newName.trim()">
						{{ t("common.save") }}
					</v-btn>
				</v-card-actions>
			</v-form>
		</v-card>
	</v-dialog>
</template>
