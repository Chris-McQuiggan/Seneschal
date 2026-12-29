<script setup lang="ts">
import { mdiClose, mdiPlus } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	AlertDeviceOut,
	AreaOut,
	ModuleSettingsOut,
	DevicesOut,
	QuietTimes,
} from "../api/types";

/** Messages between rooms and the household alert, which are the calls module's, and when rooms are
 * not spoken in, which is the core's. */
const PATH = "/modules/core.skill.calls/settings";
const QUIET = "/settings/quiet-times";

interface Quiet {
	area: string;
	start: string;
	end: string;
}

const { t } = useI18n();
const notify = ref<string[]>([]);
const quiet = ref<Quiet[]>([]);
const devices = ref<AlertDeviceOut[]>([]);
const areas = ref<AreaOut[]>([]);
/** Null until loaded; false when the module is switched off. */
const running = ref<boolean | null>(null);
const busy = ref(false);
const saved = ref(false);
const error = ref("");
/** What the last test of a device did, by device. */
const tested = ref<Record<string, string>>({});

/** What Home Assistant has, and those chosen that are gone, so that they can be taken out. */
const items = computed(() => {
	const known = devices.value.map((d) => ({
		title: d.critical ? d.name : t("calls.notCritical", { name: d.name }),
		value: d.id,
	}));
	const ids = new Set(known.map((d) => d.value));
	const gone = notify.value.filter((id) => !ids.has(id));
	return [...known, ...gone.map((id) => ({ title: id, value: id }))];
});
const title = (id: string): string =>
	items.value.find((d) => d.value === id)?.title ?? id;

/** The rooms to choose from for one row: those no other row has. */
function rooms(row: Quiet) {
	const taken = new Set(
		quiet.value.filter((q) => q !== row).map((q) => q.area),
	);
	const known = areas.value.map((a) => ({ title: a.name, value: a.id }));
	if (row.area && !known.some((a) => a.value === row.area)) {
		known.push({ title: row.area, value: row.area });
	}
	return known.filter((a) => !taken.has(a.value));
}
const complete = computed(() =>
	quiet.value.every((q) => q.area && q.start && q.end),
);

function take([out, times]: [ModuleSettingsOut, QuietTimes]): void {
	const value = out.value as { notify?: string[] };
	notify.value = [...(value.notify ?? [])];
	quiet.value = Object.entries(times.rooms ?? {}).flatMap(([area, q]) =>
		q ? [{ area, ...q }] : [],
	);
	running.value = out.module.enabled;
}

const words = (err: unknown): string =>
	err instanceof Error ? err.message : String(err);

async function save(): Promise<void> {
	busy.value = true;
	saved.value = false;
	try {
		const rooms = Object.fromEntries(
			quiet.value.map(({ area, start, end }) => [area, { start, end }]),
		);
		take(
			await Promise.all([
				api<ModuleSettingsOut>("PUT", PATH, {
					value: { notify: notify.value },
				}),
				api<QuietTimes>("PUT", QUIET, { rooms }),
			]),
		);
		saved.value = true;
		error.value = "";
	} catch (err) {
		error.value = words(err);
	} finally {
		busy.value = false;
	}
}

async function test(device: string): Promise<void> {
	tested.value = { ...tested.value, [device]: t("calls.testing") };
	let result = t("calls.tested");
	try {
		await api("POST", "/calls/test", { device });
	} catch (err) {
		result = words(err);
	}
	tested.value = { ...tested.value, [device]: result };
}

onMounted(async () => {
	try {
		take(
			await Promise.all([
				api<ModuleSettingsOut>("GET", PATH),
				api<QuietTimes>("GET", QUIET),
			]),
		);
	} catch (err) {
		error.value = words(err);
		return;
	}
	if (!running.value) return;
	// Either may fail while Home Assistant is away; what is stored is still shown.
	const [found, places] = await Promise.allSettled([
		api<AlertDeviceOut[]>("GET", "/calls/devices"),
		api<DevicesOut>("GET", "/satellites"),
	]);
	if (found.status === "fulfilled") devices.value = found.value;
	else error.value = words(found.reason);
	if (places.status === "fulfilled") areas.value = places.value.areas;
	else error.value = words(places.reason);
});
</script>

<template>
	<h1 class="text-h5 mb-2">{{ t("calls.title") }}</h1>
	<p class="mb-4">{{ t("calls.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<v-alert
		v-if="running === false"
		type="info"
		class="mb-4"
		data-test="calls-off"
	>
		<i18n-t keypath="calls.off">
			<template #modules
				><router-link to="/modules">{{
					t("app.nav.modules")
				}}</router-link></template
			>
		</i18n-t>
	</v-alert>
	<template v-if="running !== null">
		<v-card :title="t('calls.alert')" class="mb-4">
			<v-card-text>
				<v-alert type="warning" class="mb-4" :text="t('calls.notAnAlarm')" />
				<p class="mb-3">{{ t("calls.alertIntro") }}</p>
				<p class="mb-3">
					<i18n-t keypath="calls.phrases">
						<template #phrases
							><router-link to="/phrases">{{
								t("app.nav.phrases")
							}}</router-link></template
						>
					</i18n-t>
				</p>
				<v-select
					v-model="notify"
					:items="items"
					:label="t('calls.notify')"
					:hint="t('calls.notifyHint')"
					persistent-hint
					multiple
					chips
					data-test="alert-devices"
				/>
				<v-list v-if="notify.length" density="compact">
					<v-list-item
						v-for="id in notify"
						:key="id"
						:title="title(id)"
						:subtitle="tested[id]"
						data-test="alert-device"
					>
						<template #append>
							<v-btn
								variant="text"
								:disabled="!running"
								data-test="test-device"
								@click="test(id)"
								>{{ t("calls.test") }}</v-btn
							>
						</template>
					</v-list-item>
				</v-list>
			</v-card-text>
		</v-card>
		<v-card :title="t('calls.quiet')" class="mb-4">
			<v-card-text>
				<p class="mb-3">{{ t("calls.quietIntro") }}</p>
				<div
					v-for="(row, i) in quiet"
					:key="i"
					class="d-flex align-center flex-wrap ga-3 mb-3"
					data-test="quiet-row"
				>
					<v-select
						v-model="row.area"
						:items="rooms(row)"
						:label="t('calls.room')"
						hide-details
						max-width="16rem"
					/>
					<v-text-field
						v-model="row.start"
						type="time"
						:label="t('calls.from')"
						hide-details
						max-width="9rem"
					/>
					<v-text-field
						v-model="row.end"
						type="time"
						:label="t('calls.until')"
						hide-details
						max-width="9rem"
					/>
					<v-btn
						:icon="mdiClose"
						variant="text"
						:aria-label="t('calls.remove')"
						data-test="remove-quiet"
						@click="quiet.splice(i, 1)"
					/>
				</div>
				<v-btn
					variant="text"
					:prepend-icon="mdiPlus"
					data-test="add-quiet"
					@click="quiet.push({ area: '', start: '22:00', end: '07:00' })"
					>{{ t("calls.addQuiet") }}</v-btn
				>
			</v-card-text>
		</v-card>
		<v-btn
			color="primary"
			:disabled="!complete"
			:loading="busy"
			data-test="save-calls"
			@click="save"
			>{{ t("common.save") }}</v-btn
		>
		<span v-if="saved" class="ml-3" role="status">{{ t("common.saved") }}</span>
	</template>
</template>
