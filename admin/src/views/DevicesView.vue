<script setup lang="ts">
import { mdiRefresh } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	AreaOut,
	Assignment,
	AssignmentResult,
	Choice,
	DevicesOut,
	DisplayOut,
	DisplaysOut,
	ListenForMore,
	RoomOverride,
	SatelliteOut,
	Select,
	TimerSatellite,
} from "../api/types";

const PREFERRED = "preferred";
const NO_WAKE_WORD = "no_wake_word";
const FOLLOW_HA = "";

const { t } = useI18n();
const satellites = ref<SatelliteOut[]>([]);
const areas = ref<AreaOut[]>([]);
const displays = ref<DisplayOut[]>([]);
/** Per room, the satellite chosen to hold timers started there by name. */
const timerSatellites = ref<Record<string, string | undefined>>({});
const timerError = ref("");
/** Per satellite, what it can do for a timer kept in another room; empty when not known. */
const ringing = ref<DevicesOut["ringing"]>({});
const loaded = ref(false);
const error = ref("");
/** Unsaved choices, by device and then by Assignment field. */
const drafts = ref<Record<string, Assignment>>({});
const busy = ref<Record<string, boolean>>({});
const notes = ref<
	Record<string, { type: "success" | "warning" | "error"; text: string }>
>({});

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	error.value = "";
	try {
		const data = await api<DevicesOut>("GET", "/satellites");
		satellites.value = data.satellites;
		areas.value = data.areas;
		timerSatellites.value = { ...data.timer_satellites };
		ringing.value = data.ringing;
		drafts.value = {};
		notes.value = {};
	} catch (err) {
		error.value = message(err);
	} finally {
		loaded.value = true;
	}
	try {
		displays.value = (await api<DisplaysOut>("GET", "/displays")).displays;
	} catch (err) {
		error.value ||= message(err);
	}
}

/** The display clients set to be with this satellite. */
function displaysOf(sat: SatelliteOut): DisplayOut[] {
	return displays.value.filter(
		(d) => d.pairing.satellite_device_id === sat.device_id,
	);
}

type Field = keyof Assignment;

function field(kind: "wake_word" | "assistant", index: number): Field {
	return `${kind}_${index}` as Field;
}

function value(sat: SatelliteOut, key: Field, select: Select): string | null {
	return drafts.value[sat.device_id]?.[key] ?? select.current;
}

function choose(
	sat: SatelliteOut,
	key: Field,
	select: Select,
	option: string,
): void {
	const draft = { ...drafts.value[sat.device_id] };
	if (option === select.current) delete draft[key];
	else draft[key] = option;
	drafts.value = { ...drafts.value, [sat.device_id]: draft };
}

function settable(sat: SatelliteOut): boolean {
	return sat.slots.some(
		(slot) => slot.wake_word?.available || slot.assistant?.available,
	);
}

function changed(sat: SatelliteOut): boolean {
	return Object.keys(drafts.value[sat.device_id] ?? {}).length > 0;
}

function wakeWordTitle(choice: Choice): string {
	return choice.value === NO_WAKE_WORD ? t("devices.noWakeWord") : choice.value;
}

function assistantTitle(choice: Choice): string {
	if (choice.value === PREFERRED) return t("devices.preferred");
	if (choice.character_name)
		return t("devices.character", {
			character: choice.character_name,
			pipeline: choice.value,
		});
	return t("devices.otherPipeline", { pipeline: choice.value });
}

function replace(updated: SatelliteOut): void {
	satellites.value = satellites.value.map((s) =>
		s.device_id === updated.device_id ? updated : s,
	);
}

async function apply(sat: SatelliteOut): Promise<void> {
	const id = sat.device_id;
	busy.value = { ...busy.value, [id]: true };
	try {
		const result = await api<AssignmentResult>(
			"PUT",
			`/satellites/${encodeURIComponent(id)}`,
			drafts.value[id] ?? {},
		);
		replace(result.satellite);
		const rest = { ...drafts.value };
		delete rest[id];
		drafts.value = rest;
		notes.value = {
			...notes.value,
			[id]: result.settled
				? { type: "success", text: t("devices.applied") }
				: { type: "warning", text: t("devices.disagree") },
		};
	} catch (err) {
		notes.value = {
			...notes.value,
			[id]: { type: "error", text: message(err) },
		};
	} finally {
		busy.value = { ...busy.value, [id]: false };
	}
}

function roomItems(sat: SatelliteOut): { title: string; value: string }[] {
	const ha = sat.ha_area
		? t("devices.followHa", { area: sat.ha_area.name })
		: t("devices.followHaNone");
	return [
		{ title: ha, value: FOLLOW_HA },
		...areas.value.map((a) => ({ title: a.name, value: a.id })),
	];
}

/** Save a setting of Seneschal's own for a satellite, which applies at once. */
async function save(
	sat: SatelliteOut,
	setting: string,
	body: RoomOverride | ListenForMore,
): Promise<void> {
	const id = sat.device_id;
	try {
		replace(
			await api<SatelliteOut>(
				"PUT",
				`/satellites/${encodeURIComponent(id)}/${setting}`,
				body,
			),
		);
	} catch (err) {
		notes.value = {
			...notes.value,
			[id]: { type: "error", text: message(err) },
		};
	}
}

function setRoom(sat: SatelliteOut, areaId: string): Promise<void> {
	return save(sat, "room", { area_id: areaId === FOLLOW_HA ? null : areaId });
}

type More = ListenForMore["more"];

/** Whether a satellite listens for more after a reply; what "automatic" comes to depends on
 * whether a display that is connected now can end its wait. */
function moreItems(sat: SatelliteOut): { title: string; value: More }[] {
	return [
		{
			title: sat.more_ends ? t("devices.moreAuto") : t("devices.moreAutoNot"),
			value: "auto",
		},
		{ title: t("devices.moreOn"), value: "on" },
		{ title: t("devices.moreOff"), value: "off" },
	];
}

function moreHint(sat: SatelliteOut): string {
	if (sat.more === "off") return t("devices.moreHint.off");
	if (sat.more === "on")
		return sat.more_ends
			? t("devices.moreHint.onEnds")
			: t("devices.moreHint.on");
	return sat.more_ends
		? t("devices.moreHint.autoEnds")
		: t("devices.moreHint.auto");
}

/** Rooms with more than one satellite, which can choose the one that holds their timers. */
const sharedRooms = computed(() =>
	areas.value
		.map((area) => ({
			area,
			satellites: satellites.value.filter((s) => s.room?.id === area.id),
		}))
		.filter((room) => room.satellites.length > 1),
);

function timerItems(
	choices: SatelliteOut[],
): { title: string; value: string }[] {
	const first = choices[0]?.name ?? "";
	return [
		{ title: t("devices.timersFirst", { name: first }), value: FOLLOW_HA },
		...choices.map((s) => ({ title: s.name, value: s.device_id })),
	];
}

async function setTimerSatellite(area: AreaOut, device: string): Promise<void> {
	timerError.value = "";
	const body: TimerSatellite = {
		device_id: device === FOLLOW_HA ? null : device,
	};
	try {
		await api<null>(
			"PUT",
			`/areas/${encodeURIComponent(area.id)}/timer-satellite`,
			body,
		);
		const next = { ...timerSatellites.value };
		if (body.device_id) next[area.id] = body.device_id;
		else delete next[area.id];
		timerSatellites.value = next;
	} catch (err) {
		timerError.value = message(err);
	}
}

/** What a satellite that is online lacks to ring for a timer in another room. */
function ringNote(sat: SatelliteOut): string {
	const can = ringing.value[sat.device_id];
	if (!sat.online || can === undefined || can === "rings") return "";
	return t(`devices.ringing.${can}`);
}

const empty = computed(
	() => loaded.value && !error.value && satellites.value.length === 0,
);

onMounted(load);
</script>

<template>
	<div class="d-flex align-center flex-wrap ga-2 mb-4">
		<h1 class="text-h5 mr-auto">{{ t("devices.title") }}</h1>
		<v-btn
			:icon="mdiRefresh"
			:aria-label="t('devices.refresh')"
			variant="text"
			@click="load"
		/>
	</div>
	<p class="text-medium-emphasis mb-4">{{ t("devices.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<p v-if="!loaded">{{ t("common.loading") }}</p>
	<v-alert v-if="empty" type="info" :text="t('devices.none')" />
	<v-alert
		v-if="satellites.length"
		type="info"
		variant="tonal"
		class="mb-4"
		:text="t('devices.timersLost')"
		data-test="timers-lost"
	/>

	<v-card
		v-for="sat in satellites"
		:key="sat.device_id"
		class="mb-4"
		:data-device="sat.device_id"
	>
		<v-card-item>
			<v-card-title class="d-flex align-center ga-2">
				{{ sat.name }}
				<v-chip
					size="x-small"
					:color="sat.online ? 'success' : undefined"
					variant="tonal"
				>
					{{ sat.online ? t("devices.online") : t("devices.offline") }}
				</v-chip>
			</v-card-title>
			<v-card-subtitle>{{ sat.entity_id }}</v-card-subtitle>
		</v-card-item>
		<v-card-text>
			<v-select
				:model-value="sat.room_override ?? FOLLOW_HA"
				:items="roomItems(sat)"
				:label="t('devices.room')"
				:hint="t('devices.roomHint')"
				persistent-hint
				class="mb-4"
				data-test="room"
				@update:model-value="(v: string) => setRoom(sat, v)"
			/>
			<v-select
				:model-value="sat.more"
				:items="moreItems(sat)"
				:label="t('devices.more')"
				:hint="moreHint(sat)"
				persistent-hint
				class="mb-4"
				data-test="more"
				@update:model-value="(more: More) => save(sat, 'more', { more })"
			/>
			<div
				v-for="display in displaysOf(sat)"
				:key="display.pairing.id"
				class="d-flex align-center flex-wrap ga-2 mb-4"
				data-test="display"
			>
				<router-link to="/displays">{{
					t("devices.display", { name: display.name ?? display.pairing.name })
				}}</router-link>
				<v-chip
					size="x-small"
					:color="display.connected ? 'success' : undefined"
					variant="tonal"
				>
					{{ display.connected ? t("devices.online") : t("devices.offline") }}
				</v-chip>
				<v-chip
					v-for="capability in display.capabilities"
					:key="capability"
					size="x-small"
					variant="outlined"
				>
					{{ t(`displays.capability.${capability}`) }}
				</v-chip>
			</div>
			<v-row v-for="slot in sat.slots" :key="slot.index" dense>
				<v-col cols="12" sm="6">
					<v-select
						v-if="slot.wake_word"
						:model-value="
							value(sat, field('wake_word', slot.index), slot.wake_word)
						"
						:items="slot.wake_word.options"
						:item-title="wakeWordTitle"
						item-value="value"
						:label="t('devices.wakeWord', { n: slot.index })"
						:disabled="!slot.wake_word.available"
						:data-test="`wake-${slot.index}`"
						@update:model-value="
							(v: string) =>
								slot.wake_word &&
								choose(sat, field('wake_word', slot.index), slot.wake_word, v)
						"
					/>
					<p v-else class="text-medium-emphasis pt-4">
						{{ t("devices.wakeWordOnSatellite") }}
					</p>
				</v-col>
				<v-col cols="12" sm="6">
					<v-select
						v-if="slot.assistant"
						:model-value="
							value(sat, field('assistant', slot.index), slot.assistant)
						"
						:items="slot.assistant.options"
						:item-title="assistantTitle"
						item-value="value"
						:label="t('devices.answeredBy')"
						:disabled="!slot.assistant.available"
						:data-test="`assistant-${slot.index}`"
						@update:model-value="
							(v: string) =>
								slot.assistant &&
								choose(sat, field('assistant', slot.index), slot.assistant, v)
						"
					/>
				</v-col>
			</v-row>
			<p
				v-if="sat.slots.length > 0 && !settable(sat)"
				class="text-medium-emphasis"
			>
				{{ t("devices.offlineNote") }}
			</p>
			<p v-if="sat.slots.length === 0" class="text-medium-emphasis">
				{{ t("devices.noSelects") }}
			</p>
			<p
				v-if="ringNote(sat)"
				class="text-body-2 text-medium-emphasis mt-2"
				data-test="ringing"
			>
				{{ ringNote(sat) }}
			</p>
			<v-alert
				v-if="notes[sat.device_id]"
				:type="notes[sat.device_id]?.type"
				class="mt-2"
				density="compact"
				:text="notes[sat.device_id]?.text"
			/>
		</v-card-text>
		<v-card-actions v-if="settable(sat)">
			<v-spacer />
			<v-btn
				color="primary"
				:disabled="!changed(sat)"
				:loading="busy[sat.device_id]"
				data-test="apply"
				@click="apply(sat)"
			>
				{{ t("devices.apply") }}
			</v-btn>
		</v-card-actions>
	</v-card>

	<v-card v-if="sharedRooms.length" class="mb-4" data-test="timers">
		<v-card-title>{{ t("devices.timers") }}</v-card-title>
		<v-card-text>
			<p class="text-body-2 mb-4">{{ t("devices.timersIntro") }}</p>
			<v-alert v-if="timerError" type="error" class="mb-4" :text="timerError" />
			<v-select
				v-for="room in sharedRooms"
				:key="room.area.id"
				:model-value="timerSatellites[room.area.id] ?? ''"
				:items="timerItems(room.satellites)"
				:label="room.area.name"
				:data-area="room.area.id"
				class="mb-2"
				style="max-width: 28rem"
				@update:model-value="setTimerSatellite(room.area, $event)"
			/>
		</v-card-text>
	</v-card>
</template>
