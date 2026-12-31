/**
 * A display client for the Surface API in Node, to start another from. Its one dependency is
 * `ws`: Node's own WebSocket cannot check a certificate by its fingerprint.
 *
 *   SENESCHAL_PAIRING=seneschal:... node client.mjs
 *
 * The panel's Display clients page gives the pairing code when the display is paired.
 */
import { Agent, get } from "node:https";
import { connect as connectTls } from "node:tls";
import WebSocket from "ws";

const PATH = "/api/surface";
/** The Surface API versions this client speaks. The core picks one, or says which it speaks. */
const PROTOCOLS = ["0.2"];
const PAIRING_PREFIX = "seneschal:";
const METHOD_NOT_FOUND = -32601;
const INTERNAL_ERROR = -32603;
/** Without a ping for this long, the core is gone: it sends one every 15 s. */
const SILENCE_MS = 40_000;

/**
 * What a pairing code holds: the core's address, the client's token and the fingerprint of the
 * core's certificate. A code pasted with spaces or line breaks in it is read all the same.
 */
export function readPairing(code) {
	const text = code.replace(/\s+/g, "");
	if (!text.startsWith(PAIRING_PREFIX))
		throw new Error(`a pairing code starts with ${PAIRING_PREFIX}`);
	try {
		const data = Buffer.from(text.slice(PAIRING_PREFIX.length), "base64url");
		const { url, token, fingerprint } = JSON.parse(data.toString("utf8"));
		if (![url, token, fingerprint].every((part) => typeof part === "string"))
			throw new Error("a part is missing");
		return { url, token, fingerprint };
	} catch (error) {
		throw new Error("the pairing code is not complete: copy it again", {
			cause: error,
		});
	}
}

/**
 * Connections to the core, whose certificate is its own: known by its fingerprint, not by who
 * signed it. The fingerprint is checked before anything is sent, so that the token never reaches
 * another server. (`rejectUnauthorized: false` alone would send it to anyone.)
 */
class PinnedAgent extends Agent {
	#pin;

	constructor(fingerprint) {
		// A resumed session would carry no certificate to check.
		super({ maxCachedSessions: 0 });
		this.#pin = fingerprint.toUpperCase();
	}

	createConnection(options, done) {
		const socket = connectTls({ ...options, rejectUnauthorized: false });
		socket.once("error", done);
		socket.once("secureConnect", () => {
			if (socket.getPeerCertificate().fingerprint256 === this.#pin) {
				socket.off("error", done);
				done(null, socket);
			} else {
				socket.destroy(new Error("this is not the core that was paired"));
			}
		});
	}
}

export class SurfaceClient {
	#url;
	#agent;
	#headers;
	#socket = null;
	#silence;
	#lastId = 0;
	#seq = 0;
	#waiting = new Map();
	#handlers;

	/** `handlers` answer the core's requests and take its notifications, by method. */
	constructor({ pairing, handlers }) {
		const { url, token, fingerprint } = readPairing(pairing);
		this.#url = url;
		this.#agent = new PinnedAgent(fingerprint);
		this.#headers = { Authorization: `Bearer ${token}` };
		this.#handlers = handlers;
	}

	/** Connect and say hello. Resolves to the core's welcome; rejects with why it refused. */
	async connect(hello, onClose = () => {}) {
		const socket = new WebSocket(this.#url + PATH, {
			agent: this.#agent,
			headers: this.#headers,
		});
		this.#socket = socket;
		const alive = () => {
			clearTimeout(this.#silence);
			this.#silence = setTimeout(() => socket.terminate(), SILENCE_MS);
		};
		socket.on("ping", alive);
		socket.on("message", (data) => void this.#receive(String(data)));
		await new Promise((resolve, reject) => {
			socket.once("open", resolve);
			// A token that is not paired is a 401 here.
			socket.once("error", reject);
		});
		alive();
		socket.on("error", () => {}); // a close always follows
		socket.on("close", () => {
			clearTimeout(this.#silence);
			for (const { reject } of this.#waiting.values())
				reject(new Error("the core closed the connection"));
			this.#waiting.clear();
			onClose();
		});
		return this.request("hello", { protocols: PROTOCOLS, ...hello });
	}

	/** Send a request; resolves to its result, or rejects with the core's error. */
	request(method, params) {
		const id = ++this.#lastId;
		return new Promise((resolve, reject) => {
			this.#waiting.set(id, { resolve, reject });
			this.#send({ id, method, params });
		});
	}

	/** Send one of the updates: `commands.update`, `lists.update` and the others. */
	update(method, params) {
		return this.request(method, { seq: ++this.#seq, ...params });
	}

	/** A character's portrait, or another of its pictures, by the path the core gave: a WebP
	 * image, or null. */
	portrait(path) {
		const url = this.#url.replace(/^wss:/, "https:") + path;
		return new Promise((resolve, reject) => {
			get(url, { agent: this.#agent, headers: this.#headers }, async (res) => {
				try {
					const parts = await res.toArray();
					if (res.statusCode === 200) resolve(Buffer.concat(parts));
					else if (res.statusCode === 404) resolve(null);
					else reject(new Error(`HTTP ${res.statusCode}`));
				} catch (error) {
					reject(error);
				}
			}).once("error", reject);
		});
	}

	close() {
		this.#socket?.close();
	}

	#send(message) {
		this.#socket.send(JSON.stringify({ jsonrpc: "2.0", ...message }));
	}

	async #receive(text) {
		const { id, method, params, result, error } = JSON.parse(text);
		if (method === undefined) {
			const waiting = this.#waiting.get(id);
			this.#waiting.delete(id);
			if (error)
				waiting?.reject(Object.assign(new Error(error.message), error));
			else waiting?.resolve(result);
			return;
		}
		const handler = this.#handlers[method];
		if (id == null) {
			handler?.(params); // a notification: nothing is answered
			return;
		}
		if (!handler) {
			const message = `no method ${method}`;
			this.#send({ id, error: { code: METHOD_NOT_FOUND, message } });
			return;
		}
		try {
			this.#send({ id, result: await handler(params) });
		} catch (error) {
			this.#send({
				id,
				error: { code: INTERNAL_ERROR, message: String(error) },
			});
		}
	}
}

/** The recipes this display has, by the value its lists give for each. */
const RECIPES = { r1: "Pancakes", r2: "Cottage pie", r3: "Fish pie" };

const named = (ids) => ({
	values: ids.map((id) => ({ value: id, names: [RECIPES[id]] })),
});
const opened = (id) => ({
	status: "done",
	outcome: "core.recipe.opened",
	facts: { recipe: RECIPES[id] },
});

/**
 * The path of the picture to show: the one for the mood of what the character says, or else for
 * what the assistant is doing, or else the portrait; null when the character has none of them.
 */
export function picture({ portrait, portraits }, { state, mood }) {
	return portraits[mood] ?? portraits[state] ?? portrait;
}

/**
 * What voice may do on this display: what each command does, and how it went. Seneschal has the
 * words for those that begin with `core.`, and each character its own for the replies that do.
 */
const COMMANDS = {
	"core.recipe.open": ({ recipe }) => opened(recipe),
	"core.recipe.search": async ({ query }, client) => {
		const found = Object.keys(RECIPES).filter((id) =>
			RECIPES[id].toLowerCase().includes(query.toLowerCase()),
		);
		// What is now on the screen, for "open the second one" and "the fish one".
		await client.update("lists.update", { lists: { item: named(found) } });
		const facts = { app: "Recipes", query, count: found.length };
		return found.length
			? { status: "done", outcome: "core.search.shown", facts }
			: {
					status: "refused",
					outcome: "core.search.nothing",
					facts: { app: "Recipes", query },
				};
	},
	"core.item.open": ({ item }) => opened(item),
	// Nothing plays here: "pause" is then for whatever else plays in the room.
	"core.media.pause": () => ({ status: "passed" }),
	// Something only this display does, with sentences and a reply of its own.
	large_text: () => ({
		status: "done",
		outcome: "example.large_text",
		facts: { size: "large" },
	}),
};

/** A display with recipes to open, a step's timer to offer, and the assistant to show. */
async function main() {
	// Who is shown and what they are doing. Either changes without the other.
	let character = null;
	let doing = { state: "idle", mood: null };
	const look = () =>
		console.log("shows", character && picture(character, doing));
	const client = new SurfaceClient({
		pairing: process.env.SENESCHAL_PAIRING ?? "",
		handlers: {
			"command.invoke": ({ command, arguments: args }) => {
				console.log("invoke", command, JSON.stringify(args));
				return COMMANDS[command](args, client);
			},
			"offer.accept": ({ id }) => {
				console.log("accept", id);
				return {
					status: "done",
					outcome: "core.timer.started",
					facts: { duration: 300 },
				};
			},
			"assistant.state": (now) => {
				doing = now;
				console.log("state", now.state);
				look();
			},
			// What someone said, as it was understood, and then what the character says.
			"assistant.heard": ({ text }) => console.log("heard", text),
			"assistant.reply": ({ text }) => console.log("reply", text),
			"assistant.character": async (now) => {
				character = now;
				look();
				// A real client fetches the others too, and keeps each by its path.
				const image = now.portrait && (await client.portrait(now.portrait));
				console.log("character", now.name, image ? image.length : 0);
			},
			"assistant.no_character": () => {
				character = null;
				look();
			},
			"reminders.coming": ({ state, reminders }) =>
				console.log("coming", state, reminders.length),
			"reminders.due": ({ reminders }) => {
				for (const { text, aloud, quiet } of reminders)
					console.log("due", text, aloud || quiet ? "" : "with a sound");
			},
			"display.place": ({ area }) => console.log("place", area?.name ?? "none"),
		},
	});
	const welcome = await client.connect(
		{
			instance: "example",
			// The product's name: the keys of its own replies begin with `example.`.
			namespace: "example",
			capabilities: ["display", "avatar", "captions", "reminders"],
		},
		// A real client connects again, waiting a little longer each time.
		() => process.exit(),
	);
	console.log("welcome", welcome.core);
	console.log("place", welcome.place.area?.name ?? "none");
	await client.update("commands.update", {
		replace: true,
		commands: [
			{ id: "core.recipe.open" },
			{ id: "core.recipe.search" },
			{ id: "core.item.open" },
			{ id: "core.media.pause" },
			{
				id: "large_text",
				description: "Make the text larger",
				sentences: { en: ["make the (text|writing) (bigger|larger)"] },
				outcomes: [
					{
						key: "example.large_text",
						facts: { size: "text" },
						lines: { en: "The text is {size} now." },
					},
				],
			},
		],
	});
	await client.update("lists.update", {
		lists: { recipe: named(Object.keys(RECIPES)) },
	});
	await client.update("offers.update", {
		offers: [{ id: "step-2", kind: "timer", names: ["batter"], duration: 300 }],
	});
	console.log("ready");
}

if (import.meta.main) {
	main().catch((error) => {
		console.error(String(error));
		process.exit(1);
	});
}
