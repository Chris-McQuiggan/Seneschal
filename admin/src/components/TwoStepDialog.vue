<script setup lang="ts">
// Two-step sign-in (ADR-027): turning it on with an authenticator app, making new recovery
// codes, and turning it off for oneself or for an administrator who has lost their phone.
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { api } from "../api/client";
import type {
	AccountOut,
	NewAuthenticatorOut,
	RecoveryCodesOut,
} from "../api/types";
import { qrCode, qrPath } from "../qr";
import { session } from "../session";

const props = defineProps<{
	action: "on" | "codes" | "off";
	account: AccountOut;
}>();
const emit = defineEmits<{ close: []; changed: [] }>();

const { t } = useI18n();
const password = ref("");
const code = ref("");
const authenticator = ref<NewAuthenticatorOut | null>(null);
const codes = ref<string[]>([]);
const copied = ref(false);
const error = ref("");
const busy = ref(false);

const own = computed(() => props.account.id === session.account?.id);
const title = computed(() => {
	if (codes.value.length) return t("twoStep.recoveryTitle");
	if (props.action === "on") return t("twoStep.turnOn");
	if (props.action === "codes") return t("twoStep.newCodes");
	return own.value
		? t("twoStep.turnOff")
		: t("twoStep.turnOffFor", { name: props.account.name });
});
const intro = computed(() => {
	if (props.action === "on") return t("twoStep.intro");
	if (props.action === "codes") return t("twoStep.newCodesIntro");
	return own.value ? t("twoStep.turnOffIntro") : t("twoStep.turnOffOther");
});
const submitText = computed(() => {
	if (authenticator.value) return t("twoStep.confirm");
	return props.action === "on" ? t("twoStep.next") : title.value;
});
const qr = computed(() => {
	if (!authenticator.value) return null;
	const rows = qrCode(authenticator.value.uri);
	return { path: qrPath(rows), size: rows.length + 8 };
});
/** In groups of four, as it is easier to type. */
const key = computed(
	() => authenticator.value?.secret.match(/.{1,4}/g)?.join(" ") ?? "",
);
const canCopy = computed(() => navigator.clipboard !== undefined);

async function step(): Promise<void> {
	if (authenticator.value) {
		const out = await api<RecoveryCodesOut>("PUT", "/account/authenticator", {
			code: code.value,
		});
		authenticator.value = null;
		codes.value = out.codes;
	} else if (props.action === "on") {
		authenticator.value = await api<NewAuthenticatorOut>(
			"POST",
			"/account/authenticator",
			{ password: password.value },
		);
	} else if (props.action === "codes") {
		const out = await api<RecoveryCodesOut>("POST", "/account/recovery-codes", {
			password: password.value,
		});
		codes.value = out.codes;
	} else {
		await api<void>("POST", `/accounts/${props.account.id}/two-step-off`, {
			password: password.value,
		});
		emit("close");
	}
	password.value = "";
	if (codes.value.length || props.action === "off") emit("changed");
}

async function submit(): Promise<void> {
	busy.value = true;
	error.value = "";
	try {
		await step();
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	} finally {
		busy.value = false;
	}
}

async function copy(): Promise<void> {
	try {
		await navigator.clipboard.writeText(codes.value.join("\n"));
		copied.value = true;
	} catch (err) {
		error.value = err instanceof Error ? err.message : String(err);
	}
}
</script>

<template>
	<v-dialog :model-value="true" max-width="480" persistent>
		<v-card :title="title">
			<template v-if="codes.length">
				<v-card-text>
					<p class="mb-4">{{ t("twoStep.recoveryIntro") }}</p>
					<ul class="codes" data-test="recovery-codes">
						<li v-for="item in codes" :key="item">
							<code>{{ item }}</code>
						</li>
					</ul>
					<v-alert v-if="error" type="error" class="mt-4" :text="error" />
				</v-card-text>
				<v-card-actions>
					<v-btn v-if="canCopy" variant="text" @click="copy">
						{{ copied ? t("twoStep.copied") : t("twoStep.copy") }}
					</v-btn>
					<v-spacer />
					<v-btn color="primary" data-test="saved" @click="emit('close')">
						{{ t("twoStep.saved") }}
					</v-btn>
				</v-card-actions>
			</template>
			<v-form v-else @submit.prevent="submit">
				<v-card-text>
					<template v-if="authenticator && qr">
						<p class="mb-2">{{ t("twoStep.scan") }}</p>
						<svg
							class="qr"
							role="img"
							:aria-label="t('twoStep.qr')"
							:viewBox="`-4 -4 ${qr.size} ${qr.size}`"
							shape-rendering="crispEdges"
						>
							<rect x="-4" y="-4" width="100%" height="100%" fill="#fff" />
							<path :d="qr.path" fill="#000" />
						</svg>
						<p class="mt-2">{{ t("twoStep.cannotScan") }}</p>
						<p class="mb-4">
							<code data-test="setup-key">{{ key }}</code>
						</p>
						<v-text-field
							v-model="code"
							:label="t('twoStep.enterCode')"
							name="one-time-code"
							autocomplete="one-time-code"
							inputmode="numeric"
							autofocus
						/>
					</template>
					<template v-else>
						<p class="mb-4">{{ intro }}</p>
						<v-text-field
							:model-value="session.account?.name ?? ''"
							:label="t('common.name')"
							name="username"
							autocomplete="username"
							readonly
						/>
						<v-text-field
							v-model="password"
							:label="t('twoStep.yourPassword')"
							type="password"
							name="current-password"
							autocomplete="current-password"
						/>
					</template>
					<v-alert v-if="error" type="error" class="mt-4" :text="error" />
				</v-card-text>
				<v-card-actions>
					<v-spacer />
					<v-btn variant="text" @click="emit('close')">{{
						t("common.cancel")
					}}</v-btn>
					<v-btn type="submit" color="primary" :loading="busy">{{
						submitText
					}}</v-btn>
				</v-card-actions>
			</v-form>
		</v-card>
	</v-dialog>
</template>

<style scoped>
.qr {
	display: block;
	width: 100%;
	max-width: 260px;
	margin: 0 auto;
}
.codes {
	list-style: none;
	padding: 0;
	columns: 2;
}
</style>
