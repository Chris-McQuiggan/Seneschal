<script setup lang="ts">
// Request traces (ADR-022): each request's steps and how long each took. They hold no
// transcripts and no names, only the attributes the core keeps.
import { mdiRefresh } from "@mdi/js";
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type { SpanOut, TraceSummary } from "../api/types";
import { formatInstant } from "../format";

const { t } = useI18n();
const traces = ref<TraceSummary[] | null>(null);
const open = ref<TraceSummary | null>(null);
const spans = ref<SpanOut[]>([]);
const error = ref("");

function ms(us: number): string {
	return us >= 10_000
		? `${Math.round(us / 1000)} ms`
		: `${(us / 1000).toFixed(1)} ms`;
}

function message(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

async function load(): Promise<void> {
	error.value = "";
	try {
		traces.value = await api<TraceSummary[]>("GET", "/traces");
	} catch (err) {
		error.value = message(err);
	}
}

async function show(trace: TraceSummary): Promise<void> {
	error.value = "";
	try {
		spans.value = await api<SpanOut[]>("GET", `/traces/${trace.trace_id}`);
		open.value = trace;
	} catch (err) {
		error.value = message(err);
	}
}

/** Each span's depth, and where its bar starts and ends as a share of the trace. */
const rows = computed(() => {
	const trace = open.value;
	if (!trace) return [];
	const depth = new Map<string, number>();
	const total = Math.max(trace.duration_us, 1);
	return spans.value.map((span) => {
		const level = span.parent_id ? (depth.get(span.parent_id) ?? 0) + 1 : 0;
		depth.set(span.span_id, level);
		const left = Math.min(
			100,
			Math.max(0, ((span.start_ms - trace.start_ms) * 1000 * 100) / total),
		);
		const width = Math.max(
			0.5,
			Math.min(100 - left, (span.duration_us * 100) / total),
		);
		return { span, level, left, width };
	});
});

onMounted(load);
</script>

<template>
	<div class="d-flex align-center mb-4">
		<h1 class="text-h5">{{ t("traces.title") }}</h1>
		<v-spacer />
		<v-btn
			:icon="mdiRefresh"
			:aria-label="t('traces.refresh')"
			variant="text"
			data-test="refresh"
			@click="load"
		/>
	</div>
	<p class="text-body-2 mb-4">{{ t("traces.about") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<template v-if="traces">
		<p v-if="!traces.length" class="text-body-2" data-test="no-traces">
			{{ t("traces.none") }}
		</p>
		<v-table v-else density="compact" data-test="traces">
			<thead>
				<tr>
					<th>{{ t("traces.when") }}</th>
					<th>{{ t("traces.step") }}</th>
					<th>{{ t("traces.character") }}</th>
					<th>{{ t("traces.outcome") }}</th>
					<th class="text-right">{{ t("traces.took") }}</th>
				</tr>
			</thead>
			<tbody>
				<tr
					v-for="trace in traces"
					:key="trace.trace_id"
					:data-trace="trace.trace_id"
					style="cursor: pointer"
					@click="show(trace)"
				>
					<td class="text-no-wrap">{{ formatInstant(trace.start_ms) }}</td>
					<td>
						<code>{{ trace.name }}</code>
						<v-chip
							v-if="trace.status === 'error'"
							color="error"
							size="x-small"
							class="ml-2"
							>{{ t("traces.error") }}</v-chip
						>
					</td>
					<td>{{ trace.character ?? "" }}</td>
					<td>
						<code v-if="trace.outcome">{{ trace.outcome }}</code>
					</td>
					<td class="text-right text-no-wrap">{{ ms(trace.duration_us) }}</td>
				</tr>
			</tbody>
		</v-table>
	</template>
	<v-progress-linear v-else-if="!error" indeterminate />
	<v-dialog
		:model-value="open !== null"
		max-width="900"
		@update:model-value="open = null"
	>
		<v-card v-if="open" :title="formatInstant(open.start_ms)" data-test="trace">
			<v-card-text>
				<v-table density="compact">
					<tbody>
						<tr
							v-for="row in rows"
							:key="row.span.span_id"
							:data-span="row.span.name"
						>
							<td :style="{ paddingLeft: `${row.level * 16 + 16}px` }">
								<code>{{ row.span.name }}</code>
								<div class="text-caption">
									{{
										Object.entries(row.span.attributes)
											.map(([k, v]) => `${k.replace(/^seneschal\./, "")}: ${v}`)
											.join(", ")
									}}
								</div>
							</td>
							<td style="width: 45%">
								<div style="position: relative; height: 12px">
									<div
										:style="{
											position: 'absolute',
											left: `${row.left}%`,
											width: `${row.width}%`,
											height: '100%',
											borderRadius: '2px',
										}"
										:class="
											row.span.status === 'error' ? 'bg-error' : 'bg-primary'
										"
									/>
								</div>
							</td>
							<td class="text-right text-no-wrap">
								{{ ms(row.span.duration_us) }}
							</td>
						</tr>
					</tbody>
				</v-table>
			</v-card-text>
			<v-card-actions>
				<v-spacer />
				<v-btn @click="open = null">{{ t("common.close") }}</v-btn>
			</v-card-actions>
		</v-card>
	</v-dialog>
</template>
