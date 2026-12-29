<script setup lang="ts">
import {
	mdiArrowLeft,
	mdiClose,
	mdiCodeJson,
	mdiContentCopy,
	mdiDelete,
	mdiEye,
	mdiPlay,
	mdiPlus,
} from "@mdi/js";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import { api, apiBlob } from "../api/client";
import type {
	CatalogueEntry,
	CharacterOut,
	LinePreviewOut,
	PackOut,
	PackPreviewOut,
	PackSampleOut,
	PacksOut,
} from "../api/types";
import { player } from "../media";
import {
	editText,
	type Fact,
	factType,
	type FactType,
	fromText,
	inputType,
} from "../facts";
import {
	DEFAULT_KEY,
	fallbackOf,
	type Group,
	lineCount,
	type Pack,
	packText,
	parsePack,
	samePack,
} from "../packs";

const LOCALE = /^[a-z]{2,3}(-[A-Z]{2})?$/;

/** One locale's pack as it is being edited. */
interface Doc {
	locale: string;
	saved: string; // the text the core holds, or "" for a pack not yet saved
	pack: Pack | null; // null while the pack is edited as JSON
	text: string; // the JSON, while the pack is edited as JSON
	problems: string[];
}

interface KeyItem {
	key: string;
	description: string;
	family: boolean;
	lines: number;
	uses: string | null;
}

const { t } = useI18n();
const route = useRoute();
const router = useRouter();
const id = computed(() => String(route.params.id));

const character = ref<CharacterOut | null>(null);
const catalogue = ref<CatalogueEntry[]>([]);
const shipped = ref<string[]>([]);
const docs = ref<Doc[]>([]);
const tab = ref<string>("");
const selected = ref<string>(DEFAULT_KEY);
const filter = ref("");
const error = ref("");
const saveError = ref("");
const saving = ref(false);
const saved = ref(false);

const adding = ref(false);
const newLocale = ref("");
const startFrom = ref<string>(""); // "" for an empty pack, else a shipped locale
const addError = ref("");
const deleting = ref(false);

// Facts the administrator set for the preview, by name; null leaves a fact out. `edits` keeps
// what each field shows while it is typed, even when it is not yet a fact.
const overrides = ref<Record<string, Fact | null>>({});
const edits = ref<Record<string, string>>({});
/** Counts previews asked for, so that a slow answer never replaces a later one. */
let previews = 0;
let previewSoon: ReturnType<typeof setTimeout> | undefined;
// Where the preview's facts come from: -1 for the examples, else one of the outcome's
// read-only sources, run for real with `sourceArgs`.
const source = ref(-1);
const sourceArgs = ref<Record<string, string>>({});
const fetching = ref(false);
const fetched = ref<PackSampleOut | null>(null);
const fetchError = ref("");
const previewing = ref(false);
const preview = ref<PackPreviewOut | null>(null);
const previewError = ref("");
const playing = ref<string | null>(null);

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

function makeDoc(out: PackOut, saved: string): Doc {
	const pack = parsePack(out.text);
	return {
		locale: out.locale,
		saved,
		pack,
		text: out.text,
		problems: out.problems,
	};
}

function currentText(doc: Doc): string {
	return doc.pack ? packText(doc.pack) : doc.text;
}

function isDirty(doc: Doc): boolean {
	return !samePack(currentText(doc), doc.saved);
}

const doc = computed(() => docs.value.find((d) => d.locale === tab.value));
const anyDirty = computed(() => docs.value.some(isDirty));

async function load(): Promise<void> {
	error.value = "";
	try {
		const all = await api<CharacterOut[]>("GET", "/characters");
		character.value = all.find((c) => c.character.id === id.value) ?? null;
		if (!character.value) {
			error.value = t("responses.noCharacter");
			return;
		}
		const out = await api<PacksOut>("GET", `/characters/${id.value}/packs`);
		catalogue.value = out.outcomes;
		shipped.value = out.shipped;
		docs.value = out.packs.map((p) => makeDoc(p, p.text));
		tab.value = docs.value[0]?.locale ?? "";
		select(selected.value);
	} catch (err) {
		error.value = message(err);
	}
}

const allItems = computed<KeyItem[]>(() => {
	const pack = doc.value?.pack;
	if (!pack) return [];
	const items = new Map<string, KeyItem>();
	const add = (
		key: string,
		description = "",
		family = false,
		plain = false,
	) => {
		if (items.has(key)) return;
		const own = pack.get(key);
		items.set(key, {
			key,
			description,
			family,
			lines: lineCount(own),
			uses: own?.length ? null : fallbackOf(key, pack.keys(), plain),
		});
	};
	add(DEFAULT_KEY, t("responses.defaultKey"));
	for (const entry of catalogue.value) {
		add(entry.key, entry.description, entry.family, entry.plain);
	}
	for (const key of pack.keys()) add(key, t("responses.packOnly"));
	return [...items.values()];
});

const keyItems = computed<KeyItem[]>(() => {
	const words = filter.value.trim().toLowerCase();
	return allItems.value.filter(
		(i) =>
			!words ||
			i.key.includes(words) ||
			i.description.toLowerCase().includes(words),
	);
});

const item = computed(() =>
	allItems.value.find((i) => i.key === selected.value),
);

const entry = computed(() =>
	catalogue.value.find((e) => e.key === selected.value),
);

const groups = computed<Group[]>(
	() => doc.value?.pack?.get(selected.value) ?? [],
);

function keyStatus(item: KeyItem): string {
	if (item.lines > 0) return t("responses.lines", item.lines);
	if (item.uses) return t("responses.uses", { key: item.uses });
	return t("responses.plain");
}

function select(key: string): void {
	selected.value = key;
	preview.value = null;
	previewError.value = "";
	overrides.value = {};
	edits.value = {};
	source.value = -1;
	sourceArgs.value = {};
	fetched.value = null;
	fetchError.value = "";
	void runPreview();
}

const sources = computed(() => entry.value?.sources ?? []);

const sourceItems = computed(() => [
	{ title: t("responses.fromExamples"), value: -1 },
	...sources.value.map((s, i) => ({
		title: t("responses.fromTool", { tool: s.tool, module: s.module }),
		value: i,
	})),
]);

function useExamples(): void {
	overrides.value = {};
	edits.value = {};
	fetched.value = null;
	fetchError.value = "";
	void runPreview();
}

function setSource(value: number): void {
	source.value = value;
	if (value < 0) useExamples();
}

/** Runs the chosen read-only tool for real, and previews with exactly the facts it gave. */
async function fetchReal(): Promise<void> {
	const d = doc.value;
	const tool = sources.value[source.value];
	if (!d || !tool) return;
	const key = selected.value;
	const elsewhere = () => selected.value !== key || doc.value !== d;
	fetching.value = true;
	fetchError.value = "";
	try {
		const out = await api<PackSampleOut>(
			"POST",
			`/characters/${id.value}/packs/${d.locale}/sample`,
			{ tool: tool.tool, arguments: sourceArgs.value },
		);
		if (elsewhere()) return;
		fetched.value = out;
		const real: Record<string, Fact | null> = {};
		const names = new Set([
			...Object.keys(entry.value?.facts ?? {}),
			...Object.keys(preview.value?.facts ?? {}),
		]);
		for (const name of names) real[name] = null; // left out unless the tool gave it
		for (const [name, fact] of Object.entries(out.facts)) {
			if (fact) real[name] = fact;
		}
		overrides.value = real;
		edits.value = {};
		await runPreview();
	} catch (err) {
		if (elsewhere()) return;
		fetched.value = null;
		fetchError.value = message(err);
	} finally {
		fetching.value = false;
	}
}

const lineRefs = computed(() =>
	(preview.value?.references ?? []).filter((r) => r.kind === "line"),
);
const conditionRefs = computed(() =>
	(preview.value?.references ?? []).filter((r) => r.kind === "condition"),
);

async function copy(text: string): Promise<void> {
	await navigator.clipboard?.writeText(text).catch(() => undefined);
}

function editGroups(change: (groups: Group[]) => void): void {
	const pack = doc.value?.pack;
	if (!pack) return;
	const list = [...(pack.get(selected.value) ?? [])];
	change(list);
	if (list.length > 0) pack.set(selected.value, list);
	else pack.delete(selected.value); // no lines: the key falls back again
	saved.value = false;
}

function addGroup(): void {
	editGroups((list) => list.push({ say: [""], when: "", weight: 1 }));
}

function removeGroup(index: number): void {
	editGroups((list) => list.splice(index, 1));
}

function addLine(group: Group): void {
	group.say.push("");
	saved.value = false;
}

function removeLine(group: Group, index: number): void {
	if (group.say.length > 1) group.say.splice(index, 1);
	else removeGroup(groups.value.indexOf(group));
	saved.value = false;
}

function setLine(group: Group, index: number, value: string): void {
	group.say[index] = value;
	saved.value = false;
}

function setWeight(group: Group, value: string): void {
	const n = Number(value);
	group.weight = Number.isFinite(n) && n > 0 ? n : 1;
	saved.value = false;
}

const jsonError = ref("");

function asJson(on: boolean): void {
	const d = doc.value;
	if (!d) return;
	jsonError.value = "";
	if (on && d.pack) {
		d.text = packText(d.pack);
		d.pack = null;
	} else if (!on && !d.pack) {
		const pack = parsePack(d.text);
		if (pack) d.pack = pack;
		else jsonError.value = t("responses.notLines");
	}
}

async function runPreview(): Promise<void> {
	const d = doc.value;
	if (!d) return;
	previews += 1;
	const mine = previews;
	previewing.value = true;
	previewError.value = "";
	try {
		const out = await api<PackPreviewOut>(
			"POST",
			`/characters/${id.value}/packs/${d.locale}/preview`,
			{ key: selected.value, text: currentText(d), facts: overrides.value },
		);
		if (mine === previews) preview.value = out;
	} catch (err) {
		if (mine !== previews) return;
		preview.value = null;
		previewError.value = message(err);
	} finally {
		if (mine === previews) previewing.value = false;
	}
}

function previewOf(group: number, line: number): LinePreviewOut | undefined {
	return preview.value?.lines.find((l) => l.group === group && l.line === line);
}

interface FactRow {
	name: string;
	type: FactType;
	optional: boolean;
	left: boolean; // left out of the preview
	text: string;
	invalid: boolean;
	unit: string | null;
}

/** Each fact the outcome declares or the preview was given, as the administrator can set it. */
const factRows = computed<FactRow[]>(() => {
	if (!preview.value) return [];
	const given = preview.value.facts;
	const zone = preview.value.timezone;
	const specs = entry.value?.facts ?? {};
	const names = [...new Set([...Object.keys(specs), ...Object.keys(given)])];
	return names.map((name) => {
		const spec = specs[name];
		const fact = given[name];
		const type = spec?.type ?? (fact ? factType(fact) : "text");
		const typed = edits.value[name];
		return {
			name,
			type,
			optional: spec?.optional ?? false,
			// The choice shows at once, before the preview it asks for comes back.
			left:
				name in overrides.value
					? overrides.value[name] === null
					: fact === undefined,
			text: typed ?? (fact ? editText(fact, zone) : ""),
			invalid:
				typed !== undefined && fromText(type, typed, fact, zone) === null,
			unit: fact && "unit" in fact ? (fact.unit ?? null) : null,
		};
	});
});

function previewAgain(): void {
	clearTimeout(previewSoon);
	previewSoon = setTimeout(() => void runPreview(), 400);
}

function setFact(row: FactRow, text: string): void {
	edits.value = { ...edits.value, [row.name]: text };
	const fact = fromText(
		row.type,
		text,
		preview.value?.facts[row.name],
		preview.value?.timezone,
	);
	if (fact === null) return;
	overrides.value = { ...overrides.value, [row.name]: fact };
	previewAgain();
}

function leaveOut(row: FactRow, out: boolean): void {
	const next = { ...overrides.value };
	if (out) next[row.name] = null;
	else delete next[row.name]; // the sample again
	overrides.value = next;
	const typed = { ...edits.value };
	delete typed[row.name];
	edits.value = typed;
	previewAgain();
}

async function play(spoken: string, at: string): Promise<void> {
	const c = character.value?.character;
	if (!c) return;
	playing.value = at;
	previewError.value = "";
	try {
		const audio = await apiBlob("POST", "/voices/preview", {
			text: spoken,
			voice: c.voice,
			language: c.language,
		});
		await player.play(audio);
	} catch (err) {
		previewError.value = message(err);
	} finally {
		playing.value = null;
	}
}

async function save(): Promise<void> {
	const d = doc.value;
	if (!d) return;
	saving.value = true;
	saveError.value = "";
	const sent = currentText(d);
	try {
		const out = await api<PackOut>(
			"PUT",
			`/characters/${id.value}/packs/${d.locale}`,
			{ text: sent },
		);
		d.saved = out.text;
		d.problems = [];
		if (currentText(d) !== sent) return; // edited meanwhile: keep it, still to be saved
		d.text = out.text;
		d.pack = d.pack ? parsePack(out.text) : null;
		saved.value = true;
	} catch (err) {
		saveError.value = message(err);
	} finally {
		saving.value = false;
	}
}

function openAdd(): void {
	const taken = new Set(docs.value.map((d) => d.locale));
	newLocale.value = "";
	startFrom.value = shipped.value.find((l) => !taken.has(l)) ?? "";
	addError.value = "";
	adding.value = true;
}

const startItems = computed(() => [
	{ title: t("responses.startEmpty"), value: "" },
	...shipped.value.map((l) => ({
		title: t("responses.startShipped", { locale: l }),
		value: l,
	})),
]);

async function addLocale(): Promise<void> {
	const locale = newLocale.value.trim() || startFrom.value;
	addError.value = "";
	if (!LOCALE.test(locale)) {
		addError.value = t("responses.badLocale");
		return;
	}
	if (docs.value.some((d) => d.locale === locale)) {
		addError.value = t("responses.haveLocale", { locale });
		return;
	}
	let text = "{}\n";
	if (startFrom.value) {
		try {
			const out = await api<PackOut>(
				"GET",
				`/shipped-packs/${startFrom.value}`,
			);
			text = out.text;
		} catch (err) {
			addError.value = message(err);
			return;
		}
	}
	docs.value.push(makeDoc({ locale, text, problems: [] }, ""));
	tab.value = locale;
	adding.value = false;
}

async function removeLocale(): Promise<void> {
	const d = doc.value;
	deleting.value = false;
	if (!d) return;
	saveError.value = "";
	try {
		if (d.saved) {
			await api<void>("DELETE", `/characters/${id.value}/packs/${d.locale}`);
		}
		docs.value = docs.value.filter((x) => x !== d);
		tab.value = docs.value[0]?.locale ?? "";
	} catch (err) {
		saveError.value = message(err);
	}
}

watch(tab, () => {
	previews += 1; // whatever is on its way is for the other language
	previewing.value = false;
	preview.value = null;
	previewError.value = "";
	saveError.value = "";
	jsonError.value = "";
	saved.value = false;
});

function warnOnUnload(event: BeforeUnloadEvent): void {
	if (anyDirty.value) event.preventDefault();
}

// Asks before leaving the page with unsaved changes, while the page is open.
const stopGuard = router.beforeEach(
	(to, from) =>
		to.path === from.path ||
		!anyDirty.value ||
		window.confirm(t("responses.leave")),
);
onMounted(() => {
	window.addEventListener("beforeunload", warnOnUnload);
	void load();
});
onBeforeUnmount(() => {
	clearTimeout(previewSoon);
	stopGuard();
	window.removeEventListener("beforeunload", warnOnUnload);
});
</script>

<template>
	<div class="d-flex align-center flex-wrap ga-2 mb-4">
		<v-btn
			:icon="mdiArrowLeft"
			variant="text"
			:to="{ name: 'characters' }"
			:aria-label="t('responses.back')"
		/>
		<h1 class="text-h5 mr-auto">
			{{ t("responses.title", { name: character?.character.name ?? id }) }}
		</h1>
		<v-btn
			v-if="character"
			:prepend-icon="mdiPlus"
			variant="tonal"
			data-test="add-locale"
			@click="openAdd"
		>
			{{ t("responses.addLocale") }}
		</v-btn>
	</div>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<p v-else-if="character && docs.length === 0" class="mb-4">
		{{ t("responses.noPacks") }}
	</p>

	<template v-if="docs.length > 0">
		<v-tabs v-model="tab" class="mb-4">
			<v-tab
				v-for="d in docs"
				:key="d.locale"
				:value="d.locale"
				:data-locale="d.locale"
			>
				{{ d.locale }}{{ isDirty(d) ? " •" : "" }}
			</v-tab>
		</v-tabs>

		<template v-if="doc">
			<v-alert
				v-if="doc.problems.length > 0"
				type="warning"
				class="mb-4"
				data-test="problems"
			>
				{{ t("responses.problems") }}
				<ul class="ml-4">
					<li v-for="p in doc.problems" :key="p">{{ p }}</li>
				</ul>
			</v-alert>

			<div class="d-flex align-center flex-wrap ga-2 mb-4">
				<v-switch
					:model-value="doc.pack === null"
					:label="t('responses.asJson')"
					:prepend-icon="mdiCodeJson"
					color="primary"
					hide-details
					density="compact"
					data-test="as-json"
					@update:model-value="(v: boolean | null) => asJson(!!v)"
				/>
				<v-spacer />
				<v-btn
					:prepend-icon="mdiDelete"
					variant="text"
					color="error"
					data-test="delete-locale"
					@click="deleting = true"
				>
					{{ t("responses.deleteLocale", { locale: doc.locale }) }}
				</v-btn>
				<v-btn
					color="primary"
					:loading="saving"
					:disabled="!isDirty(doc)"
					data-test="save"
					@click="save"
				>
					{{ t("common.save") }}
				</v-btn>
			</div>
			<v-alert
				v-if="jsonError"
				type="error"
				density="compact"
				class="mb-4"
				:text="jsonError"
			/>
			<v-alert
				v-if="saveError"
				type="error"
				class="mb-4 pre-line"
				data-test="save-error"
				:text="saveError"
			/>
			<v-alert
				v-if="saved && !isDirty(doc)"
				type="success"
				density="compact"
				class="mb-4"
				:text="t('common.saved')"
			/>

			<v-textarea
				v-if="doc.pack === null"
				v-model="doc.text"
				class="json"
				:label="t('responses.json')"
				rows="24"
				spellcheck="false"
				data-test="json"
			/>

			<v-row v-else>
				<v-col cols="12" md="4">
					<v-text-field
						v-model="filter"
						:label="t('responses.filter')"
						density="compact"
						clearable
						hide-details
						class="mb-2"
					/>
					<v-list density="compact" class="keys" data-test="keys">
						<v-list-item
							v-for="k in keyItems"
							:key="k.key"
							:active="k.key === selected"
							:title="k.family ? `${k.key}.*` : k.key"
							:subtitle="keyStatus(k)"
							:data-key="k.key"
							@click="select(k.key)"
						/>
					</v-list>
				</v-col>

				<v-col cols="12" md="8">
					<h2 class="text-h6">{{ selected }}</h2>
					<p v-if="item?.description" class="text-body-2 mb-2">
						{{ item.description }}
					</p>
					<p v-if="entry?.family" class="text-body-2 mb-2">
						{{ t("responses.family", { key: selected }) }}
					</p>
					<div
						v-if="entry && Object.keys(entry.facts).length > 0"
						class="mb-4"
						data-test="facts"
					>
						<span class="text-body-2 mr-2">{{ t("responses.facts") }}</span>
						<v-chip
							v-for="(spec, name) in entry.facts"
							:key="name"
							size="small"
							class="mr-1 mb-1"
							:title="spec?.description ?? ''"
						>
							{{ "{" + name + "}" }} · {{ spec?.type
							}}{{ spec?.optional ? ` · ${t("responses.optional")}` : "" }}
						</v-chip>
					</div>
					<p v-else-if="selected === DEFAULT_KEY" class="text-body-2 mb-4">
						{{ t("responses.defaultHelp") }}
					</p>

					<p v-if="groups.length === 0" class="mb-4" data-test="no-lines">
						{{
							item?.uses
								? t("responses.noLinesUses", { key: item.uses })
								: t("responses.noLines")
						}}
					</p>

					<v-card
						v-for="(group, g) in groups"
						:key="g"
						variant="outlined"
						class="mb-4"
						:data-group="g"
					>
						<v-card-text>
							<v-row density="compact">
								<v-col cols="12" sm="9">
									<v-text-field
										v-model="group.when"
										:label="t('responses.when')"
										:hint="t('responses.whenHint')"
										density="compact"
										data-test="when"
										@update:model-value="saved = false"
									/>
								</v-col>
								<v-col cols="12" sm="3">
									<v-text-field
										:model-value="String(group.weight)"
										type="number"
										:label="t('responses.weight')"
										density="compact"
										min="0.1"
										step="0.1"
										@update:model-value="(v: string) => setWeight(group, v)"
									/>
								</v-col>
							</v-row>
							<div
								v-for="(line, n) in group.say"
								:key="n"
								:data-line="`${g}.${n}`"
							>
								<div class="d-flex align-center ga-1">
									<v-text-field
										:model-value="line"
										:label="t('responses.line', { n: n + 1 })"
										density="compact"
										hide-details
										data-test="line"
										@update:model-value="(v: string) => setLine(group, n, v)"
									/>
									<v-btn
										:icon="mdiClose"
										variant="text"
										size="small"
										:aria-label="t('responses.removeLine')"
										data-test="remove-line"
										@click="removeLine(group, n)"
									/>
								</div>
								<div
									v-if="previewOf(g, n)"
									class="preview text-body-2 ml-2 mb-2"
									data-test="line-preview"
								>
									<template v-if="previewOf(g, n)?.text">
										<v-btn
											:icon="mdiPlay"
											variant="text"
											size="x-small"
											:loading="playing === `${g}.${n}`"
											:aria-label="t('responses.play')"
											data-test="play"
											@click="play(previewOf(g, n)?.spoken ?? '', `${g}.${n}`)"
										/>
										<span>{{ previewOf(g, n)?.text }}</span>
										<span
											v-if="previewOf(g, n)?.spoken !== previewOf(g, n)?.text"
											class="text-medium-emphasis"
										>
											— {{ t("responses.spoken") }}
											{{ previewOf(g, n)?.spoken }}
										</span>
									</template>
									<span v-else class="text-warning">
										{{
											t("responses.notSaid", {
												reason: previewOf(g, n)?.reason ?? "",
											})
										}}
									</span>
									<div
										v-for="w in previewOf(g, n)?.warnings ?? []"
										:key="w"
										class="text-warning"
										data-test="line-warning"
									>
										{{ t("responses.warning", { warning: w }) }}
									</div>
								</div>
							</div>
						</v-card-text>
						<v-card-actions>
							<v-btn
								:prepend-icon="mdiPlus"
								variant="text"
								size="small"
								data-test="add-line"
								@click="addLine(group)"
							>
								{{ t("responses.addLine") }}
							</v-btn>
							<v-spacer />
							<v-btn
								variant="text"
								size="small"
								color="error"
								data-test="remove-group"
								@click="removeGroup(g)"
							>
								{{ t("responses.removeGroup") }}
							</v-btn>
						</v-card-actions>
					</v-card>

					<div class="d-flex align-center flex-wrap ga-2">
						<v-btn
							:prepend-icon="mdiPlus"
							variant="tonal"
							data-test="add-group"
							@click="addGroup"
						>
							{{ t("responses.addGroup") }}
						</v-btn>
						<v-spacer />
						<v-btn
							:prepend-icon="mdiEye"
							:loading="previewing"
							variant="tonal"
							data-test="preview"
							@click="runPreview"
						>
							{{ t("responses.preview") }}
						</v-btn>
					</div>
					<v-alert
						v-if="previewError"
						type="error"
						class="mt-4 pre-line"
						data-test="preview-error"
						:text="previewError"
					/>
					<div
						v-if="preview && (factRows.length > 0 || sources.length > 0)"
						class="mt-4"
						data-test="sample-facts"
					>
						<h3 class="text-subtitle-1">{{ t("responses.sampleFacts") }}</h3>
						<p class="text-body-2 mb-2">{{ t("responses.sampleHelp") }}</p>
						<template v-if="sources.length > 0">
							<v-select
								:model-value="source"
								:items="sourceItems"
								:label="t('responses.factsFrom')"
								density="compact"
								hide-details
								class="mb-2"
								data-test="source"
								@update:model-value="setSource"
							/>
							<div
								v-if="sources[source]"
								class="d-flex align-center flex-wrap ga-2 mb-2"
							>
								<v-text-field
									v-for="(type, name) in sources[source]?.arguments"
									:key="name"
									v-model="sourceArgs[name]"
									:label="
										type?.endsWith('?')
											? t('responses.argumentOptional', { name })
											: name
									"
									density="compact"
									hide-details
									data-test="argument"
									@keyup.enter="fetchReal"
								/>
								<v-btn
									:loading="fetching"
									variant="tonal"
									data-test="fetch"
									@click="fetchReal"
								>
									{{ t("responses.fetch") }}
								</v-btn>
							</div>
							<v-alert
								v-if="fetchError"
								type="error"
								density="compact"
								class="mb-2"
								:text="fetchError"
							/>
							<v-alert
								v-if="fetched && fetched.key !== selected"
								type="warning"
								density="compact"
								class="mb-2"
								data-test="fetched-other"
								:text="
									t('responses.fetchedOther', {
										key: fetched.key,
										wanted: selected,
									})
								"
							/>
							<v-alert
								v-else-if="fetched"
								type="success"
								density="compact"
								class="mb-2"
								data-test="fetched"
								:text="t('responses.fetched', { key: fetched.key })"
							/>
						</template>
						<p
							v-else-if="selected !== DEFAULT_KEY"
							class="text-body-2 text-medium-emphasis mb-2"
							data-test="no-source"
						>
							{{ t("responses.noSource") }}
						</p>
						<v-row
							v-for="row in factRows"
							:key="row.name"
							density="compact"
							align="center"
							:data-fact="row.name"
						>
							<v-col cols="12" sm="8">
								<v-text-field
									:model-value="row.text"
									:type="inputType(row.type)"
									:label="`{${row.name}} · ${row.type}`"
									:suffix="row.unit ?? undefined"
									:disabled="row.left"
									:error-messages="
										row.invalid
											? t('responses.badFact', { type: row.type })
											: []
									"
									density="compact"
									hide-details="auto"
									data-test="fact"
									@update:model-value="(v: string) => setFact(row, v)"
								/>
							</v-col>
							<v-col cols="12" sm="4">
								<v-checkbox
									:model-value="row.left"
									:label="
										row.optional
											? t('responses.leaveOutOptional')
											: t('responses.leaveOut')
									"
									density="compact"
									hide-details
									data-test="leave-out"
									@update:model-value="
										(v: boolean | null) => leaveOut(row, !!v)
									"
								/>
							</v-col>
						</v-row>
					</div>
					<div v-if="preview" class="mt-4" data-test="references">
						<h3 class="text-subtitle-1">{{ t("responses.references") }}</h3>
						<p class="text-body-2 mb-2">{{ t("responses.referencesHelp") }}</p>
						<v-table density="compact">
							<thead>
								<tr>
									<th>{{ t("responses.inLine") }}</th>
									<th>{{ t("responses.says") }}</th>
								</tr>
							</thead>
							<tbody>
								<tr v-for="r in lineRefs" :key="r.text" :data-ref="r.text">
									<td>
										<code>{{ r.text }}</code>
										<v-btn
											:icon="mdiContentCopy"
											variant="text"
											size="x-small"
											:aria-label="t('responses.copy')"
											@click="copy(r.text)"
										/>
									</td>
									<td>{{ r.value ?? t("responses.nothing") }}</td>
								</tr>
								<tr v-if="lineRefs.length === 0">
									<td colspan="2" class="text-medium-emphasis">
										{{ t("responses.noFacts") }}
									</td>
								</tr>
							</tbody>
							<thead>
								<tr>
									<th>{{ t("responses.inCondition") }}</th>
									<th>{{ t("responses.comparesAs") }}</th>
								</tr>
							</thead>
							<tbody>
								<tr v-for="r in conditionRefs" :key="r.text" :data-ref="r.text">
									<td>
										<code>{{ r.text }}</code>
										<v-btn
											:icon="mdiContentCopy"
											variant="text"
											size="x-small"
											:aria-label="t('responses.copy')"
											@click="copy(r.text)"
										/>
									</td>
									<td>
										<code>{{ r.value }}</code>
									</td>
								</tr>
							</tbody>
						</v-table>
					</div>
				</v-col>
			</v-row>
		</template>
	</template>

	<v-dialog v-model="adding" max-width="480">
		<v-card :title="t('responses.addLocale')">
			<v-card-text>
				<v-select
					v-model="startFrom"
					:items="startItems"
					:label="t('responses.startFrom')"
					data-test="start-from"
				/>
				<v-text-field
					v-model="newLocale"
					:label="t('responses.locale')"
					:hint="t('responses.localeHint')"
					:placeholder="startFrom || 'en'"
					persistent-hint
					data-test="locale"
				/>
				<v-alert
					v-if="addError"
					type="error"
					density="compact"
					class="mt-4"
					:text="addError"
				/>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn variant="text" @click="adding = false">{{
					t("common.cancel")
				}}</v-btn>
				<v-btn color="primary" data-test="confirm-add" @click="addLocale">
					{{ t("common.add") }}
				</v-btn>
			</v-card-actions>
		</v-card>
	</v-dialog>

	<v-dialog v-model="deleting" max-width="480">
		<v-card :title="t('responses.deleteLocale', { locale: doc?.locale ?? '' })">
			<v-card-text>{{ t("responses.deleteText") }}</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn variant="text" @click="deleting = false">{{
					t("common.cancel")
				}}</v-btn>
				<v-btn color="error" data-test="confirm-delete" @click="removeLocale">
					{{ t("common.delete") }}
				</v-btn>
			</v-card-actions>
		</v-card>
	</v-dialog>
</template>

<style scoped>
.pre-line :deep(.v-alert__content) {
	white-space: pre-line;
}
.json :deep(textarea) {
	font-family: monospace;
	tab-size: 4;
}
.keys {
	max-height: 70vh;
	overflow-y: auto;
}
</style>
