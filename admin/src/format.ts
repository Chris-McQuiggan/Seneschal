// Dates for people: in the browser's own time zone, British English (ADR-014's default locale).
const dateTime = new Intl.DateTimeFormat("en-GB", {
	dateStyle: "medium",
	timeStyle: "medium",
});

export function formatInstant(epochMs: number): string {
	return dateTime.format(new Date(epochMs));
}
