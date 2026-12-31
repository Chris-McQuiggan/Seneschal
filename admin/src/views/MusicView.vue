<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	AreaOut,
	DevicesOut,
	ModuleSettingsOut,
	MusicPlayerOut,
	PeopleOut,
} from "../api/types";

/** The settings of the Music Assistant skill: speakers, and whose music. */
const PATH = "/modules/core.skill.music_assistant/settings";
/** A select cannot show null as a choice. */
const NONE = "";

const { t } = useI18n();
const players = ref<MusicPlayerOut[]>([]);
const areas = ref<AreaOut[]>([]);
const people = ref<PeopleOut["people"][number]["person"][]>([]);
const roomPlayer = ref<Record<string, string>>({});
const defaultPlayer = ref(NONE);
const listeners = ref<Record<string, string>>({});
/** Null until loaded; false when the module is switched off. */
const running = ref<boolean | null>(null);
/** Whether the players could be read, so that none means none. */
const asked = ref(false);
const busy = ref(false);
const saved = ref(false);
const error = ref("");

const words = (err: unknown): string =>
	err instanceof Error ? err.message : String(err);

/** The rooms with something to choose: several speakers, or a choice made before. */
const rooms = computed(() =>
	areas.value
		.map((area) => ({
			area,
			here: players.value.filter((p) => p.area_id === area.id),
		}))
		.filter((r) => r.here.length > 1 || roomPlayer.value[r.area.id]),
);

/** The speakers to choose from, with one chosen before that is gone. */
function items(from: MusicPlayerOut[], chosen: string, none: string) {
	const known = from.map((p) => ({ title: p.name, value: p.id }));
	if (chosen && !known.some((p) => p.value === chosen)) {
		const name = players.value.find((p) => p.id === chosen)?.name;
		known.push({ title: name ?? chosen, value: chosen });
	}
	return [{ title: none, value: NONE }, ...known];
}

function take(out: ModuleSettingsOut): void {
	const value = out.value as {
		room_player?: Record<string, string>;
		default_player?: string | null;
		listeners?: Record<string, string>;
	};
	roomPlayer.value = { ...value.room_player };
	defaultPlayer.value = value.default_player ?? NONE;
	listeners.value = { ...value.listeners };
	running.value = out.module.enabled;
}

/** Without the entries left empty. */
const filled = (from: Record<string, string>): Record<string, string> =>
	Object.fromEntries(
		Object.entries(from).flatMap(([key, value]) => {
			const text = value.trim();
			return text ? [[key, text]] : [];
		}),
	);

async function save(): Promise<void> {
	busy.value = true;
	saved.value = false;
	try {
		const value = {
			room_player: filled(roomPlayer.value),
			default_player: defaultPlayer.value || null,
			listeners: filled(listeners.value),
		};
		take(await api<ModuleSettingsOut>("PUT", PATH, { value }));
		saved.value = true;
		error.value = "";
	} catch (err) {
		error.value = words(err);
	} finally {
		busy.value = false;
	}
}

onMounted(async () => {
	try {
		take(await api<ModuleSettingsOut>("GET", PATH));
	} catch (err) {
		error.value = words(err);
		return;
	}
	if (!running.value) return;
	// Any may fail while Home Assistant is away; what is stored is still shown.
	const [found, places, known] = await Promise.allSettled([
		api<MusicPlayerOut[]>("GET", "/music/players"),
		api<DevicesOut>("GET", "/satellites"),
		api<PeopleOut>("GET", "/people"),
	]);
	if (found.status === "fulfilled") {
		players.value = found.value;
		asked.value = true;
	} else error.value = words(found.reason);
	if (places.status === "fulfilled") areas.value = places.value.areas;
	else error.value = words(places.reason);
	if (known.status === "fulfilled")
		people.value = known.value.people.map((p) => p.person);
	else error.value = words(known.reason);
});
</script>

<template>
	<h1 class="text-h5 mb-2">{{ t("music.title") }}</h1>
	<p class="mb-4">{{ t("music.intro") }}</p>
	<v-alert v-if="error" type="error" class="mb-4" :text="error" />
	<v-alert
		v-if="running === false"
		type="info"
		class="mb-4"
		data-test="music-off"
	>
		<i18n-t keypath="music.off">
			<template #modules
				><router-link to="/skills">{{
					t("app.nav.skills")
				}}</router-link></template
			>
		</i18n-t>
	</v-alert>
	<template v-if="running">
		<v-alert
			v-if="asked && !players.length"
			type="warning"
			class="mb-4"
			data-test="no-players"
		>
			<i18n-t keypath="music.none">
				<template #health
					><router-link to="/">{{
						t("app.nav.overview")
					}}</router-link></template
				>
			</i18n-t>
		</v-alert>
		<v-card :title="t('music.speakers')" class="mb-4">
			<v-card-text>
				<p class="mb-3">{{ t("music.speakersIntro") }}</p>
				<p class="mb-3">{{ t("music.groups") }}</p>
				<v-select
					v-for="room in rooms"
					:key="room.area.id"
					:model-value="roomPlayer[room.area.id] ?? NONE"
					:items="
						items(
							room.here,
							roomPlayer[room.area.id] ?? NONE,
							t('music.automatic'),
						)
					"
					:label="room.area.name"
					:data-area="room.area.id"
					max-width="28rem"
					@update:model-value="
						(id: string) => (roomPlayer = { ...roomPlayer, [room.area.id]: id })
					"
				/>
				<v-select
					v-model="defaultPlayer"
					:items="items(players, defaultPlayer, t('music.noSpeaker'))"
					:label="t('music.default')"
					max-width="28rem"
					data-test="default-player"
				/>
			</v-card-text>
		</v-card>
		<v-card :title="t('music.people')" class="mb-4">
			<v-card-text>
				<p class="mb-3">{{ t("music.peopleIntro") }}</p>
				<p v-if="!people.length">
					<i18n-t keypath="common.noPeople">
						<template #people
							><router-link to="/people">{{
								t("app.nav.people")
							}}</router-link></template
						>
					</i18n-t>
				</p>
				<v-text-field
					v-for="person in people"
					:key="person.id"
					:model-value="listeners[person.id] ?? ''"
					:label="t('music.user', { name: person.name })"
					:data-person="person.id"
					maxlength="200"
					max-width="28rem"
					autocomplete="off"
					@update:model-value="
						(name: string) => (listeners = { ...listeners, [person.id]: name })
					"
				/>
			</v-card-text>
		</v-card>
		<v-btn
			color="primary"
			:loading="busy"
			data-test="save-music"
			@click="save"
			>{{ t("common.save") }}</v-btn
		>
		<span v-if="saved" class="ml-3" role="status">{{ t("common.saved") }}</span>
	</template>
</template>
