// happy-dom has no visualViewport, which Vuetify's overlays read; a still viewport will do.
if (!("visualViewport" in globalThis)) {
	Object.defineProperty(globalThis, "visualViewport", {
		value: Object.assign(new EventTarget(), {
			width: 1024,
			height: 768,
			offsetLeft: 0,
			offsetTop: 0,
			pageLeft: 0,
			pageTop: 0,
			scale: 1,
		}),
	});
}
