/**
 * A settings form from a module's JSON Schema (design 4.2): each top-level property becomes a
 * field of a kind the panel can edit. Lists of text are edited one item per line; anything the
 * form has no input for, such as a map, is edited as JSON.
 */

type Schema = Record<string, unknown>;

export type FieldKind =
	"boolean" | "integer" | "number" | "text" | "choice" | "lines" | "json";

/** The format of a setting whose choices the running module gives. */
export const MODULE_CHOICE = "module-choice";
/** The same for each person: a map from their ID to one of the choices. */
export const CHOICE_PER_PERSON = "module-choice-per-person";
/** Which of the choices are used, and whom each is for: a map from them. */
export const CHOICES_OF_PEOPLE = "module-choices-of-people";

export interface Field {
	name: string;
	kind: FieldKind;
	/** The schema's title, for a field the messages do not name. */
	title: string;
	/** True when null is allowed: an empty input then means "not set". */
	nullable: boolean;
	choices: string[];
	minimum?: number;
	maximum?: number;
	/** What a list's text means, such as control patterns. */
	format?: string;
	/** A list of text's default items. */
	defaults?: string[];
}

/** What an input holds while it is edited. */
export type Draft = string | boolean;

function isSchema(value: unknown): value is Schema {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The schema without a null alternative, and whether it had one. */
function unwrapNull(schema: Schema): [Schema, boolean] {
	const options = schema.anyOf;
	if (!Array.isArray(options)) return [schema, false];
	const rest = options.filter(
		(o): o is Schema => isSchema(o) && o.type !== "null",
	);
	const only = rest[0];
	if (rest.length === 1 && only !== undefined && rest.length < options.length) {
		return [{ ...only, title: schema.title }, true];
	}
	return [schema, false];
}

function kindOf(schema: Schema): FieldKind {
	if (Array.isArray(schema.enum)) return "choice";
	switch (schema.type) {
		case "boolean":
			return "boolean";
		case "integer":
			return "integer";
		case "number":
			return "number";
		case "string":
			return "text";
		case "array": {
			const items = schema.items;
			return isSchema(items) && items.type === "string" ? "lines" : "json";
		}
		default:
			return "json";
	}
}

export function fieldsOf(schema: Schema): Field[] {
	const properties = isSchema(schema.properties) ? schema.properties : {};
	return Object.entries(properties)
		.filter((entry): entry is [string, Schema] => isSchema(entry[1]))
		.map(([name, raw]) => {
			const [inner, nullable] = unwrapNull(raw);
			const field: Field = {
				name,
				kind: kindOf(inner),
				title: typeof raw.title === "string" ? raw.title : name,
				nullable,
				choices: Array.isArray(inner.enum) ? inner.enum.map(String) : [],
			};
			if (typeof inner.minimum === "number") field.minimum = inner.minimum;
			if (typeof inner.maximum === "number") field.maximum = inner.maximum;
			if (field.kind === "lines" && Array.isArray(raw.default)) {
				field.defaults = raw.default.map(String);
			}
			if (typeof raw.format === "string") field.format = raw.format;
			return field;
		});
}

export function toDraft(field: Field, value: unknown): Draft {
	switch (field.kind) {
		case "boolean":
			return value === true;
		case "lines":
			return Array.isArray(value) ? value.map(String).join("\n") : "";
		case "json":
			return JSON.stringify(value ?? null, null, 2);
		default:
			return value === null || value === undefined ? "" : String(value);
	}
}

export class DraftError extends Error {
	constructor(
		readonly field: string,
		message: string,
	) {
		super(message);
	}
}

/** The value an input's draft stands for. Numbers are checked by the core, not here, so that
 * its message is the one shown; only JSON the form cannot read is refused here. */
export function fromDraft(field: Field, draft: Draft): unknown {
	if (typeof draft === "boolean") return draft;
	const text = draft.trim();
	if (field.nullable && text === "") return null;
	switch (field.kind) {
		case "integer":
		case "number":
			return text === "" || Number.isNaN(Number(text)) ? text : Number(text);
		case "lines":
			return draft
				.split("\n")
				.map((line) => line.trim())
				.filter((line) => line !== "");
		case "json":
			try {
				return JSON.parse(text) as unknown;
			} catch {
				throw new DraftError(field.name, "not JSON");
			}
		default:
			return draft;
	}
}
