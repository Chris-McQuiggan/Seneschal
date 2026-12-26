<script setup lang="ts">
// The world every character belongs to (design 5.5, ADR-025): its name and credits, its lore,
// its calendar of real days and world events, and its bridges from real facts to world facts;
// what is on today and in the coming weeks; and its archive, to share or to restore.
import { mdiDelete, mdiDownload, mdiPencil, mdiPlus, mdiUpload } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api, apiBlob, apiUpload } from "../api/client";
import type {
	Bridge,
	Entry,
	WorldIn,
	WorldOut,
	WorldSettings,
} from "../api/types";

type RuleKind = "fixed" | "weekday" | "easter" | "on";
type Source = Bridge["source"];
type Weekday =
	| "monday"
	| "tuesday"
	| "wednesday"
	| "thursday"
	| "friday"
	| "saturday"
	| "sunday";

/** A calendar entry as the dialog edits it: every rule's fields at once. */
interface EntryForm {
	index: number | null;
	id: string;
	name: string;
	kind: "real" | "world";
	rule: RuleKind;
	month: number;
	day: number;
	weekday: Weekday;
	nth: number;
	easter: number;
	on: string;
	length: number;
	day_off: boolean;
	substitute: boolean;
}

/** A bridge as the page edits it: its map as lines of `value: fact=value, fact=value`. */
interface BridgeForm {
	source: Source;
	entity_id: string;
	lines: string;
}

const { t } = useI18n();
const data = ref<WorldOut | null>(null);
const draft = ref<WorldIn | null>(null);
const holidays = ref<string | null>(null);
const bridges = ref<BridgeForm[]>([]);
const entry = ref<EntryForm | null>(null);
const error = ref("");
const saved = ref(false);
const busy = ref(false);
const fileInput = ref<HTMLInputElement | null>(null);

const MONTHS = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];
const WEEKDAYS: Weekday[] = [
	"monday",
	"tuesday",
	"wednesday",
	"thursday",
	"friday",
	"saturday",
	"sunday",
];
const SOURCES: Source[] = [
	"season",
	"time_of_day",
	"day",
	"event",
	"weather",
	"sun",
	"moon",
];
/** The sources read from a Home Assistant entity, which their bridge names. */
const ENTITY_SOURCES = new Set<Source>(["weather", "sun", "moon"]);

/** The entities Home Assistant has for a source, to offer; any other may be typed. */
function entitiesFor(source: Source): string[] {
	const out = data.value;
	if (!out) return [];
	if (source === "weather") return Object.keys(out.weather);
	if (source === "sun") return out.suns ?? [];
	if (source === "moon") return out.moons ?? [];
	return [];
}

/** A new source: an entity bridge starts on the first entity Home Assistant offers. */
function setSource(form: BridgeForm, source: Source): void {
	form.source = source;
	if (ENTITY_SOURCES.has(source) && !form.entity_id) {
		form.entity_id = entitiesFor(source)[0] ?? "";
	}
}

const entries = computed(() => draft.value?.calendar?.entries ?? []);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

const NTH: Record<number, string> = {
	1: "first",
	2: "second",
	3: "third",
	4: "fourth",
	5: "fifth",
	[-1]: "last",
};

function nthName(n: number): string {
	return t(`world.nth.${NTH[n] ?? "first"}`);
}

function monthName(month: number): string {
	return new Date(2000, month - 1, 1).toLocaleString(undefined, {
		month: "long",
	});
}

/** A date rule in words, for the calendar's table. */
function when(rule: Entry["date"]): string {
	if (rule.fixed) return `${rule.fixed.day} ${monthName(rule.fixed.month)}`;
	if (rule.weekday) {
		const w = rule.weekday;
		return t("world.rule.weekdayText", {
			nth: nthName(w.nth),
			weekday: t(`world.weekday.${w.weekday}`),
			month: monthName(w.month),
		});
	}
	if (rule.easter !== null && rule.easter !== undefined)
		return t("world.rule.easterText", { days: rule.easter });
	return rule.on ?? "";
}

function name(id: string): string {
	return data.value?.names[id] ?? id;
}

function toForm(b: Bridge): BridgeForm {
	const lines = Object.entries(b.map).map(
		([value, facts]) =>
			`${value}: ${Object.entries(facts ?? {})
				.map(([k, v]) => `${k}=${v ?? ""}`)
				.join(", ")}`,
	);
	return {
		source: b.source,
		entity_id: b.entity_id ?? "",
		lines: lines.join("\n"),
	};
}

/** A bridge from its form; throws with the line at fault. */
function fromForm(form: BridgeForm): Bridge {
	const map: Bridge["map"] = {};
	for (const raw of form.lines.split("\n")) {
		const line = raw.trim();
		if (!line) continue;
		const colon = line.indexOf(":");
		if (colon < 1) throw new Error(t("world.badLine", { line }));
		const facts: Record<string, string> = {};
		for (const pair of line.slice(colon + 1).split(",")) {
			if (!pair.trim()) continue;
			const [key, ...rest] = pair.split("=");
			if (!key?.trim() || !rest.length)
				throw new Error(t("world.badLine", { line }));
			facts[key.trim()] = rest.join("=").trim();
		}
		map[line.slice(0, colon).trim()] = facts;
	}
	return {
		source: form.source,
		entity_id: ENTITY_SOURCES.has(form.source)
			? form.entity_id.trim() || null
			: null,
		map,
	};
}

function take(out: WorldOut): void {
	data.value = out;
	const world = out.world;
	draft.value = world ? (JSON.parse(JSON.stringify(world)) as WorldIn) : null;
	holidays.value = world?.calendar?.holidays ?? null;
	bridges.value = (world?.bridges?.bridges ?? []).map(toForm);
}

async function load(): Promise<void> {
	error.value = "";
	try {
		take(await api<WorldOut>("GET", "/world"));
	} catch (err) {
		error.value = message(err);
	}
}

async function save(): Promise<void> {
	const world = draft.value;
	if (!world) return;
	busy.value = true;
	saved.value = false;
	error.value = "";
	try {
		const body: WorldIn = {
			...world,
			calendar: {
				holidays: holidays.value?.trim() || null,
				entries: entries.value,
			},
			bridges: { bridges: bridges.value.map(fromForm) },
		};
		take(await api<WorldOut>("PUT", "/world", body));
		saved.value = true;
	} catch (err) {
		error.value = message(err);
	} finally {
		busy.value = false;
	}
}

/** The hemisphere is the household's, not the world's: it is saved at once, on its own. */
async function setHemisphere(
	hemisphere: WorldSettings["hemisphere"],
): Promise<void> {
	error.value = "";
	try {
		const out = await api<WorldOut>("PUT", "/world/settings", { hemisphere });
		if (data.value) {
			data.value = {
				...data.value,
				settings: out.settings,
				hemisphere: out.hemisphere,
				today: out.today,
			};
		}
	} catch (err) {
		error.value = message(err);
	}
}

async function reset(): Promise<void> {
	if (!window.confirm(t("world.confirmReset"))) return;
	error.value = "";
	try {
		take(await api<WorldOut>("POST", "/world/reset"));
	} catch (err) {
		error.value = message(err);
	}
}

async function exportWorld(): Promise<void> {
	error.value = "";
	try {
		const blob = await apiBlob("GET", "/world/export");
		const url = URL.createObjectURL(blob);
		const link = document.createElement("a");
		link.href = url;
		link.download = `${data.value?.world?.info.id ?? "world"}.world.zip`;
		link.click();
		setTimeout(() => URL.revokeObjectURL(url), 1000);
	} catch (err) {
		error.value = message(err);
	}
}

async function importWorld(event: Event): Promise<void> {
	const input = event.target as HTMLInputElement;
	const file = input.files?.[0];
	input.value = ""; // the same file again is a new choice
	if (!file || !window.confirm(t("world.confirmImport"))) return;
	error.value = "";
	try {
		take(await apiUpload<WorldOut>("POST", "/world/import", file));
	} catch (err) {
		error.value = message(err);
	}
}

function editEntry(index: number | null): void {
	const e = index === null ? undefined : entries.value[index];
	const rule = e?.date;
	entry.value = {
		index,
		id: e?.id ?? "",
		name: e?.name ?? "",
		kind: e?.kind ?? "world",
		rule: rule?.weekday
			? "weekday"
			: rule?.easter != null
				? "easter"
				: rule?.on
					? "on"
					: "fixed",
		month: rule?.fixed?.month ?? rule?.weekday?.month ?? 1,
		day: rule?.fixed?.day ?? 1,
		weekday: rule?.weekday?.weekday ?? "monday",
		nth: rule?.weekday?.nth ?? 1,
		easter: rule?.easter ?? 0,
		on: rule?.on ?? "",
		length: e?.length ?? 1,
		day_off: e?.day_off ?? false,
		substitute: e?.substitute ?? false,
	};
}

function keepEntry(): void {
	const f = entry.value;
	const world = draft.value;
	if (!f || !world) return;
	const date: Entry["date"] =
		f.rule === "fixed"
			? { fixed: { month: Number(f.month), day: Number(f.day) } }
			: f.rule === "weekday"
				? {
						weekday: {
							month: Number(f.month),
							weekday: f.weekday,
							nth: Number(f.nth),
						},
					}
				: f.rule === "easter"
					? { easter: Number(f.easter) }
					: { on: f.on };
	const real = f.kind === "real";
	const made: Entry = {
		id: f.id.trim(),
		name: f.name.trim(),
		kind: f.kind,
		date,
		length: Number(f.length) || 1,
		day_off: real && f.day_off,
		substitute: real && f.day_off && f.substitute,
	};
	const list = [...entries.value];
	if (f.index === null) list.push(made);
	else list[f.index] = made;
	world.calendar = { ...(world.calendar ?? {}), entries: list };
	entry.value = null;
}

function dropEntry(index: number): void {
	const world = draft.value;
	if (!world) return;
	world.calendar = {
		...(world.calendar ?? {}),
		entries: entries.value.filter((_e, i) => i !== index),
	};
}

onMounted(load);
</script>

<template>
	<div class="d-flex align-center flex-wrap ga-2 mb-4">
		<h1 class="text-h5 mr-auto">{{ t("world.title") }}</h1>
		<v-btn
			:prepend-icon="mdiDownload"
			variant="text"
			data-test="export"
			@click="exportWorld"
		>
			{{ t("world.export") }}
		</v-btn>
		<v-btn
			:prepend-icon="mdiUpload"
			variant="text"
			data-test="import"
			@click="fileInput?.click()"
		>
			{{ t("world.import") }}
		</v-btn>
		<input
			ref="fileInput"
			type="file"
			accept=".zip,application/zip"
			hidden
			data-test="import-file"
			@change="importWorld"
		/>
	</div>
	<p class="text-body-2 mb-4">{{ t("world.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="data">
		<v-alert
			v-if="data.problem"
			type="warning"
			class="mb-4"
			data-test="problem"
			:text="t('world.problem', { problem: data.problem })"
		>
			<template #append>
				<v-btn variant="text" @click="reset">{{ t("world.reset") }}</v-btn>
			</template>
		</v-alert>

		<template v-if="draft">
			<v-card
				v-if="data.today"
				:title="t('world.today')"
				class="mb-6"
				data-test="today"
			>
				<v-card-text>
					<p class="mb-2">
						{{ data.today.date }}:
						{{
							[...(data.today.days ?? []), ...(data.today.events ?? [])]
								.map(name)
								.join(", ") || t("world.nothingOn")
						}}
					</p>
					<v-chip
						v-for="(value, fact) in data.today.facts"
						:key="fact"
						size="small"
						class="mr-1 mb-1"
						>{{ fact }} = {{ value }}</v-chip
					>
					<h3 class="text-subtitle-1 mt-4">{{ t("world.coming") }}</h3>
					<p v-if="!data.coming.length" class="text-body-2">
						{{ t("world.nothingComing") }}
					</p>
					<div
						v-for="day in data.coming"
						:key="day.date"
						class="text-body-2"
						data-test="coming"
					>
						{{ day.date }}:
						{{ [...day.days, ...day.events].map(name).join(", ") }}
						<span v-if="day.days_off.length" class="text-medium-emphasis">
							({{ t("world.dayOff") }})</span
						>
					</div>
				</v-card-text>
			</v-card>

			<v-card :title="t('world.general')" class="mb-6">
				<v-card-text>
					<v-text-field
						v-model="draft.info.name"
						:label="t('common.name')"
						maxlength="64"
						data-test="name"
					/>
					<div class="d-flex flex-wrap ga-4">
						<v-text-field
							:model-value="draft.meta?.author ?? ''"
							:label="t('world.author')"
							maxlength="128"
							@update:model-value="
								draft.meta = { ...(draft.meta ?? {}), author: $event }
							"
						/>
						<v-text-field
							:model-value="draft.meta?.url ?? ''"
							:label="t('world.url')"
							@update:model-value="
								draft.meta = { ...(draft.meta ?? {}), url: $event }
							"
						/>
						<v-text-field
							:model-value="draft.meta?.version ?? ''"
							:label="t('world.version')"
							maxlength="32"
							@update:model-value="
								draft.meta = { ...(draft.meta ?? {}), version: $event }
							"
						/>
					</div>
					<v-textarea
						v-model="draft.licence"
						:label="t('world.licence')"
						rows="2"
						auto-grow
					/>
				</v-card-text>
			</v-card>

			<v-card :title="t('world.lore')" class="mb-6">
				<v-card-text>
					<p class="text-body-2 mb-2">{{ t("world.loreIntro") }}</p>
					<v-textarea
						v-model="draft.lore"
						rows="8"
						auto-grow
						data-test="lore"
					/>
				</v-card-text>
			</v-card>

			<v-card :title="t('world.calendar')" class="mb-6" data-test="calendar">
				<v-card-text>
					<v-combobox
						v-model="holidays"
						:items="data.calendars"
						:label="t('world.holidays')"
						:hint="t('world.holidaysHint')"
						persistent-hint
						clearable
						style="max-width: 24rem"
						data-test="holidays"
					/>
					<v-alert
						v-if="data.holidays_problem"
						type="warning"
						variant="tonal"
						density="compact"
						class="my-2"
						data-test="holidays-problem"
					>
						{{ data.holidays_problem }}
					</v-alert>
					<v-table v-if="entries.length" density="compact">
						<thead>
							<tr>
								<th>{{ t("common.name") }}</th>
								<th>{{ t("world.kind") }}</th>
								<th>{{ t("world.when") }}</th>
								<th>{{ t("world.length") }}</th>
								<th />
							</tr>
						</thead>
						<tbody>
							<tr v-for="(e, i) in entries" :key="e.id" :data-entry="e.id">
								<td>
									{{ e.name }}
									<div class="text-caption text-medium-emphasis">
										{{ e.id }}
									</div>
								</td>
								<td>
									{{ t(`world.kinds.${e.kind}`) }}
									<span v-if="e.day_off">· {{ t("world.dayOff") }}</span>
								</td>
								<td>{{ when(e.date) }}</td>
								<td>{{ e.length ?? 1 }}</td>
								<td class="text-right">
									<v-btn
										:icon="mdiPencil"
										:aria-label="t('world.editEntry')"
										variant="text"
										size="small"
										@click="editEntry(i)"
									/>
									<v-btn
										:icon="mdiDelete"
										:aria-label="t('common.delete')"
										variant="text"
										size="small"
										@click="dropEntry(i)"
									/>
								</td>
							</tr>
						</tbody>
					</v-table>
					<p v-else class="text-body-2">{{ t("world.noEntries") }}</p>
				</v-card-text>
				<v-card-actions>
					<v-btn
						:prepend-icon="mdiPlus"
						data-test="add-entry"
						@click="editEntry(null)"
					>
						{{ t("world.addEntry") }}
					</v-btn>
				</v-card-actions>
			</v-card>

			<v-card :title="t('world.bridges')" class="mb-6" data-test="bridges">
				<v-card-text>
					<p class="text-body-2 mb-2">{{ t("world.bridgesIntro") }}</p>
					<v-select
						:model-value="data.settings?.hemisphere ?? 'auto'"
						:items="
							(['auto', 'north', 'south'] as const).map((h) => ({
								value: h,
								title:
									h === 'auto'
										? t('world.hemispheres.auto', {
												found: t(
													`world.hemispheres.${data?.hemisphere ?? 'north'}`,
												),
											})
										: t(`world.hemispheres.${h}`),
							}))
						"
						:label="t('world.hemisphere')"
						:hint="t('world.hemisphereHint')"
						persistent-hint
						class="mb-4"
						style="max-width: 24rem"
						data-test="hemisphere"
						@update:model-value="setHemisphere"
					/>
					<div v-for="(b, i) in bridges" :key="i" class="mb-4" :data-bridge="i">
						<div class="d-flex align-start flex-wrap ga-4">
							<v-select
								:model-value="b.source"
								:items="
									SOURCES.map((s) => ({
										value: s,
										title: t(`world.source.${s}`),
									}))
								"
								:label="t('world.from')"
								style="max-width: 16rem"
								:data-test="`source-${i}`"
								@update:model-value="setSource(b, $event)"
							/>
							<v-combobox
								v-if="ENTITY_SOURCES.has(b.source)"
								v-model="b.entity_id"
								:items="entitiesFor(b.source)"
								:label="t(`world.entity.${b.source}`)"
								:hint="t('world.entityHint')"
								persistent-hint
								style="max-width: 20rem"
								:data-test="`entity-${i}`"
							/>
							<v-btn
								:icon="mdiDelete"
								:aria-label="t('common.delete')"
								variant="text"
								@click="bridges.splice(i, 1)"
							/>
						</div>
						<v-textarea
							v-model="b.lines"
							:label="t('world.map')"
							:hint="t('world.mapHint')"
							persistent-hint
							rows="3"
							auto-grow
						/>
					</div>
				</v-card-text>
				<v-card-actions>
					<v-btn
						:prepend-icon="mdiPlus"
						data-test="add-bridge"
						@click="
							bridges.push({ source: 'season', entity_id: '', lines: '' })
						"
					>
						{{ t("world.addBridge") }}
					</v-btn>
				</v-card-actions>
			</v-card>

			<div class="d-flex align-center ga-4">
				<v-btn color="primary" :loading="busy" data-test="save" @click="save">
					{{ t("common.save") }}
				</v-btn>
				<span v-if="saved" class="text-body-2">{{ t("common.saved") }}</span>
				<v-btn variant="text" class="ml-auto" @click="reset">{{
					t("world.reset")
				}}</v-btn>
			</div>
		</template>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />

	<v-dialog
		:model-value="entry !== null"
		max-width="40rem"
		@update:model-value="entry = null"
	>
		<v-card v-if="entry" :title="t('world.entry')" data-test="entry-dialog">
			<v-card-text>
				<v-text-field
					v-model="entry.name"
					:label="t('common.name')"
					maxlength="100"
				/>
				<v-text-field
					v-model="entry.id"
					:label="t('world.id')"
					:hint="t('world.idHint')"
					persistent-hint
					maxlength="64"
					data-test="entry-id"
				/>
				<v-select
					v-model="entry.kind"
					:items="[
						{ value: 'world', title: t('world.kinds.world') },
						{ value: 'real', title: t('world.kinds.real') },
					]"
					:label="t('world.kind')"
					class="mt-2"
				/>
				<v-select
					v-model="entry.rule"
					:items="
						(['fixed', 'weekday', 'easter', 'on'] as RuleKind[]).map((r) => ({
							value: r,
							title: t(`world.rule.${r}`),
						}))
					"
					:label="t('world.when')"
				/>
				<div class="d-flex flex-wrap ga-4">
					<v-select
						v-if="entry.rule === 'weekday'"
						v-model="entry.nth"
						:items="
							[1, 2, 3, 4, 5, -1].map((n) => ({ value: n, title: nthName(n) }))
						"
						:label="t('world.which')"
					/>
					<v-select
						v-if="entry.rule === 'weekday'"
						v-model="entry.weekday"
						:items="
							WEEKDAYS.map((w) => ({
								value: w,
								title: t(`world.weekday.${w}`),
							}))
						"
						:label="t('world.weekdayLabel')"
					/>
					<v-text-field
						v-if="entry.rule === 'fixed'"
						v-model.number="entry.day"
						type="number"
						min="1"
						max="31"
						:label="t('world.day')"
					/>
					<v-select
						v-if="entry.rule === 'fixed' || entry.rule === 'weekday'"
						v-model="entry.month"
						:items="MONTHS.map((m) => ({ value: m, title: monthName(m) }))"
						:label="t('world.month')"
					/>
					<v-text-field
						v-if="entry.rule === 'easter'"
						v-model.number="entry.easter"
						type="number"
						:label="t('world.easterDays')"
						:hint="t('world.easterHint')"
						persistent-hint
					/>
					<v-text-field
						v-if="entry.rule === 'on'"
						v-model="entry.on"
						type="date"
						:label="t('world.on')"
					/>
				</div>
				<v-text-field
					v-model.number="entry.length"
					type="number"
					min="1"
					max="366"
					:label="t('world.lengthDays')"
				/>
				<template v-if="entry.kind === 'real'">
					<v-checkbox
						v-model="entry.day_off"
						:label="t('world.dayOffLabel')"
						hide-details
					/>
					<v-checkbox
						v-if="entry.day_off"
						v-model="entry.substitute"
						:label="t('world.substitute')"
						hide-details
					/>
				</template>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn @click="entry = null">{{ t("common.cancel") }}</v-btn>
				<v-btn
					color="primary"
					:disabled="!entry.id.trim() || !entry.name.trim()"
					data-test="keep-entry"
					@click="keepEntry"
					>{{ t("world.keep") }}</v-btn
				>
			</v-card-actions>
		</v-card>
	</v-dialog>
</template>
