<script setup lang="ts">
// How long the database keeps what it stores (design 13): the audit log, voice match scores,
// request traces and daily snapshots, each of which may also be kept forever. The core uses new
// periods from its next hourly housekeeping on.
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { RetentionSettings } from "../api/types";

type Field =
	| "audit_days"
	| "match_scores_days"
	| "traces_days"
	| "traces_kept"
	| "feedback_days"
	| "snapshots";

/** Each field's default, used when "never delete" is switched off again, and its limits. */
const FIELDS: {
	key: Field;
	label: string;
	fallback: number;
	max: number;
	days: boolean;
}[] = [
	{
		key: "audit_days",
		label: "retention.audit",
		fallback: 365,
		max: 36500,
		days: true,
	},
	{
		key: "match_scores_days",
		label: "retention.scores",
		fallback: 30,
		max: 36500,
		days: true,
	},
	{
		key: "traces_days",
		label: "retention.traces",
		fallback: 7,
		max: 36500,
		days: true,
	},
	{
		key: "traces_kept",
		label: "retention.tracesKept",
		fallback: 1000,
		max: 1000000,
		days: false,
	},
	{
		key: "feedback_days",
		label: "retention.feedback",
		fallback: 30,
		max: 36500,
		days: true,
	},
	{
		key: "snapshots",
		label: "retention.snapshots",
		fallback: 7,
		max: 3650,
		days: false,
	},
];

const { t } = useI18n();
const form = ref<Record<Field, number | null> | null>(null);
const error = ref("");
const saved = ref(false);
const busy = ref(false);

function take(out: RetentionSettings): void {
	const value = (f: (typeof FIELDS)[number]): number | null => {
		const given = out[f.key];
		return given === undefined ? f.fallback : given;
	};
	form.value = Object.fromEntries(
		FIELDS.map((f) => [f.key, value(f)]),
	) as Record<Field, number | null>;
}

function setNever(key: Field, never: boolean | null, fallback: number): void {
	if (!form.value) return;
	form.value[key] = never ? null : fallback;
}

async function load(): Promise<void> {
	try {
		take(await api<RetentionSettings>("GET", "/settings/retention"));
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}

async function save(): Promise<void> {
	const f = form.value;
	if (!f) return;
	busy.value = true;
	error.value = "";
	saved.value = false;
	const value = (v: number | null): number | null =>
		v === null ? null : Number(v);
	try {
		take(
			await api<RetentionSettings>(
				"PUT",
				"/settings/retention",
				Object.fromEntries(FIELDS.map((d) => [d.key, value(f[d.key])])),
			),
		);
		saved.value = true;
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

onMounted(load);
</script>

<template>
	<v-card class="mb-4" :title="t('retention.title')" data-test="retention">
		<v-card-text>
			<p class="text-body-2 mb-4">{{ t("retention.intro") }}</p>
			<v-alert v-if="error" type="error" class="mb-4" :text="error" />
			<div v-if="form" class="d-flex flex-wrap ga-6">
				<div
					v-for="f in FIELDS"
					:key="f.key"
					style="width: 14rem"
					:data-field="f.key"
				>
					<v-text-field
						v-if="form[f.key] !== null"
						v-model.number="form[f.key]"
						type="number"
						min="1"
						:max="f.max"
						:label="t(f.label)"
						:suffix="f.days ? t('retention.days') : undefined"
						:data-test="`${f.key}-value`"
					/>
					<v-text-field
						v-else
						:model-value="t('retention.forever')"
						:label="t(f.label)"
						disabled
					/>
					<v-switch
						:model-value="form[f.key] === null"
						:label="t('retention.never')"
						density="compact"
						hide-details
						color="primary"
						:data-test="`${f.key}-never`"
						@update:model-value="setNever(f.key, $event, f.fallback)"
					/>
				</div>
			</div>
		</v-card-text>
		<v-card-actions>
			<v-btn
				color="primary"
				:loading="busy"
				data-test="save-retention"
				@click="save"
			>
				{{ t("common.save") }}
			</v-btn>
			<span v-if="saved" class="text-success">{{ t("common.saved") }}</span>
		</v-card-actions>
	</v-card>
</template>
