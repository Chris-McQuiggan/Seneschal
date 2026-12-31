<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { FeedbackCount, FeedbackReport } from "../api/types";
import FeedbackNotify from "../components/FeedbackNotify.vue";
import { setNewFeedback } from "../feedback";
import { formatInstant } from "../format";

/** What people told a character was wrong, for the administrator to put right. */
const { t } = useI18n();
const reports = ref<FeedbackReport[] | null>(null);
const error = ref("");
/** The report being changed. */
const busy = ref<number | null>(null);

function counted(count: FeedbackCount): void {
	setNewFeedback(count);
}

async function run(work: () => Promise<void>): Promise<void> {
	try {
		await work();
		error.value = "";
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = null;
	}
}

const mark = (report: FeedbackReport): Promise<void> =>
	run(async () => {
		busy.value = report.id;
		const done = !report.done;
		counted(
			await api<FeedbackCount>("PUT", `/feedback/${report.id}`, { done }),
		);
		report.done = done;
	});

const remove = (report: FeedbackReport): Promise<void> =>
	run(async () => {
		busy.value = report.id;
		counted(await api<FeedbackCount>("DELETE", `/feedback/${report.id}`));
		reports.value = (reports.value ?? []).filter((r) => r.id !== report.id);
	});

onMounted(() =>
	run(async () => {
		reports.value = await api<FeedbackReport[]>("GET", "/feedback");
		counted({ new: reports.value.filter((r) => !r.done).length });
	}),
);
</script>

<template>
	<h1 class="text-h5 mb-4">{{ t("feedback.title") }}</h1>
	<p class="text-body-2 mb-2">{{ t("feedback.intro") }}</p>
	<i18n-t keypath="feedback.kept" tag="p" class="text-body-2 mb-4">
		<template #general
			><router-link to="/privacy">{{
				t("app.nav.privacy")
			}}</router-link></template
		>
	</i18n-t>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<p v-if="reports && !reports.length" class="mb-4" data-test="no-feedback">
		{{ t("feedback.none") }}
	</p>
	<v-card
		v-for="report in reports ?? []"
		:key="report.id"
		class="mb-4"
		:variant="report.done ? 'tonal' : undefined"
		data-test="report"
	>
		<v-card-title class="d-flex align-center flex-wrap ga-2">
			<span>{{ formatInstant(report.at_ms) }}</span>
			<v-chip v-if="!report.done" size="small" color="primary">{{
				t("feedback.new")
			}}</v-chip>
		</v-card-title>
		<v-card-subtitle>
			{{
				[report.character ?? t("feedback.gone"), report.room, report.person]
					.filter(Boolean)
					.join(" · ")
			}}
		</v-card-subtitle>
		<v-card-text>
			<dl class="report">
				<dt>{{ t("feedback.heard") }}</dt>
				<dd>{{ report.heard }}</dd>
				<dt>{{ t("feedback.replied") }}</dt>
				<dd>{{ report.reply }}</dd>
				<dt>{{ t("feedback.expected") }}</dt>
				<dd>{{ report.expected }}</dd>
				<dt>{{ t("feedback.did") }}</dt>
				<dd>
					<code v-if="report.tool">{{ report.tool }}</code>
					<span v-if="report.tool"> → </span>
					<code>{{ report.outcome }}</code>
				</dd>
			</dl>
		</v-card-text>
		<v-card-actions class="flex-wrap">
			<v-btn
				:to="{ name: 'phrases', query: { try: report.heard } }"
				data-test="try-again"
				>{{ t("feedback.try") }}</v-btn
			>
			<v-btn
				:to="{ name: 'phrases', query: { phrase: report.heard } }"
				data-test="give-meaning"
				>{{ t("feedback.meaning") }}</v-btn
			>
			<v-btn
				v-if="report.trace_id"
				:to="{ name: 'traces', query: { trace: report.trace_id } }"
				data-test="open-trace"
				>{{ t("feedback.trace") }}</v-btn
			>
			<v-spacer />
			<v-btn
				:loading="busy === report.id"
				data-test="mark-done"
				@click="mark(report)"
				>{{ t(report.done ? "feedback.undo" : "feedback.done") }}</v-btn
			>
			<v-btn
				color="error"
				:disabled="busy === report.id"
				data-test="delete-report"
				@click="remove(report)"
				>{{ t("common.delete") }}</v-btn
			>
		</v-card-actions>
	</v-card>
	<v-progress-linear v-if="!reports && !error" indeterminate />
	<FeedbackNotify />
</template>

<style scoped>
.report {
	display: grid;
	grid-template-columns: minmax(7rem, max-content) 1fr;
	gap: 0.25rem 1rem;
}
.report dt {
	opacity: 0.75;
}
.report dd {
	overflow-wrap: anywhere;
}
</style>
