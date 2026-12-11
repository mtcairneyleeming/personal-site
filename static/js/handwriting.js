(() => {
    const script = document.currentScript;
    const toggle = document.querySelector(".handwriting-toggle");
    const passages = [...document.querySelectorAll("[data-ink][data-ink-words]")];
    if (!script || !toggle || !passages.length) return;

    const preference = "handwriting";
    // ?handwriting=debug draws the font and worksheet guides on each handwritten word.
    const debug = new URLSearchParams(location.search).get("handwriting") === "debug";
    const manifestURL = new URL(script.dataset.manifest, document.baseURI);
    // Words marked in debug mode for `ops/handwriting.py evict`, kept across pages.
    const marksKey = "handwriting-evict";
    let marks = new Map();

    function readPreference() {
        try {
            return localStorage.getItem(preference) === "on";
        } catch {
            return false;
        }
    }

    function savePreference(enabled) {
        try {
            localStorage.setItem(preference, enabled ? "on" : "off");
        } catch {
            // The button still works on the current page without storage.
        }
    }

    // Guide lines at heights above the baseline. A zero-height inline-block sits on the
    // baseline, and the lines are positioned from its bottom edge.
    function guides(asset) {
        const ruler = document.createElement("span");
        ruler.className = "handwriting-guides";
        const heights = {
            baseline: "0ex", "font-x": "1ex", "font-cap": "1cap",
            "sheet-base": asset.guides.base, "sheet-x": asset.guides.x,
            "sheet-cap": asset.guides.cap, "sheet-bottom": -asset.guides.bottom,
        };
        for (const [kind, value] of Object.entries(heights)) {
            if (value === undefined) continue;
            const height = typeof value === "number" ? value + "ex" : value;
            const line = document.createElement("span");
            line.className = "handwriting-guide handwriting-guide-" + kind;
            line.style.bottom = height;
            line.style.inlineSize = asset.width + "ex";
            ruler.append(line);
        }
        return ruler;
    }

    function readMarks() {
        try {
            return new Map(JSON.parse(localStorage.getItem(marksKey) || "[]"));
        } catch {
            return new Map();
        }
    }

    function saveMarks() {
        try {
            localStorage.setItem(marksKey, JSON.stringify([...marks]));
        } catch {
            // Marks then last for the current page only.
        }
    }

    function showMarks(status) {
        for (const word of document.querySelectorAll(".handwriting-word[data-ink-word]")) {
            word.classList.toggle("handwriting-marked", marks.has(word.dataset.inkWord));
        }
        status.textContent = marks.size
            ? `${marks.size} marked: ${[...marks.values()].join(" ")}`
            : "Click handwritten words to mark them for redrawing.";
    }

    function evictPanel() {
        const panel = document.createElement("div");
        panel.className = "handwriting-evict";
        const status = document.createElement("div");
        const copy = document.createElement("button");
        copy.type = "button";
        copy.textContent = "Copy command";
        const clear = document.createElement("button");
        clear.type = "button";
        clear.textContent = "Clear";
        panel.append(status, copy, " ", clear);

        copy.addEventListener("click", async () => {
            if (!marks.size) return;
            const command = "uv run ops/handwriting.py evict " + [...marks.keys()].join(" ");
            try {
                await navigator.clipboard.writeText(command);
                copy.textContent = "Copied";
                setTimeout(() => { copy.textContent = "Copy command"; }, 1500);
            } catch {
                prompt("Copy this command:", command);
            }
        });
        clear.addEventListener("click", () => {
            marks.clear();
            saveMarks();
            showMarks(status);
        });
        // Capture, so clicking a word inside a link marks it instead of following the link.
        document.addEventListener("click", event => {
            const word = event.target.closest?.(".handwriting-word[data-ink-word]");
            if (!word) return;
            event.preventDefault();
            event.stopPropagation();
            const key = word.dataset.inkWord;
            if (marks.has(key)) {
                marks.delete(key);
            } else {
                marks.set(key, word.querySelector(".handwriting-original").textContent);
            }
            saveMarks();
            showMarks(status);
        }, true);
        return {panel, refresh: () => showMarks(status)};
    }

    function showLegend() {
        const legend = document.createElement("div");
        legend.className = "handwriting-debug-legend";
        legend.setAttribute("aria-hidden", "true");
        for (const [kind, label] of [
            ["font-cap", "Font cap height (1cap)"],
            ["font-x", "Font x-height (1ex)"],
            ["baseline", "Baseline"],
            ["sheet-cap", "Worksheet capital rule, as scaled"],
            ["sheet-x", "Worksheet dashed line, as scaled"],
            ["sheet-base", "Worksheet baseline, as scaled"],
            ["sheet-bottom", "Worksheet box bottom, as scaled"],
            ["image", "Word image"],
        ]) {
            const row = document.createElement("div");
            const swatch = document.createElement("span");
            swatch.className = "handwriting-swatch handwriting-guide-" + kind;
            row.append(swatch, label);
            legend.append(row);
        }
        const evict = evictPanel();
        legend.append(evict.panel);
        document.body.append(legend);
        return evict.refresh;
    }

    function decorate(passage, original, words, demo, id, start) {
        let index = 0;
        const decorated = document.createDocumentFragment();
        for (const token of original.split(/(\s+)/)) {
            if (!token) continue;
            if (/^\s+$/.test(token)) {
                decorated.append(token);
                continue;
            }

            const asset = words[index++];
            // A word left out on the worksheet stays typed.
            if (!demo && !asset.src) {
                decorated.append(token);
                continue;
            }
            const word = document.createElement("span");
            word.className = "handwriting-word";
            // <prompt id>:<word index in the manifest entry>, for `evict`.
            word.dataset.inkWord = `${id}:${start + index - 1}`;

            const text = document.createElement("span");
            text.className = "handwriting-original";
            text.textContent = token;

            // The ink is the SVG used as a mask over the text colour, so CSS sets its colour
            // (handwritten links are blue, for instance).
            const visual = document.createElement("span");
            visual.className = demo ? "handwriting-visual handwriting-demo" : "handwriting-visual handwriting-ink";
            visual.setAttribute("aria-hidden", "true");
            if (demo) {
                visual.dataset.word = token;
            } else {
                const src = new URL(asset.src, manifestURL).href;
                visual.style.setProperty("-webkit-mask-image", `url("${src}")`);
                visual.style.setProperty("mask-image", `url("${src}")`);
                // Sizes are in ex, so the written x-height equals the font's.
                visual.style.inlineSize = asset.width + "ex";
                if (Number.isFinite(asset.height) && asset.height > 0) {
                    visual.style.blockSize = asset.height + "ex";
                }
                if (Number.isFinite(asset.descender) && asset.descender >= 0) {
                    visual.style.verticalAlign = -asset.descender + "ex";
                }
                // A mask reports no load errors, so check the file separately.
                const probe = new Image();
                probe.addEventListener("error", () => word.replaceWith(token), { once: true });
                probe.src = src;
            }

            word.append(text, visual);
            // Before the image, so the lines start where the word does.
            if (debug && !demo && asset.guides) visual.before(guides(asset));
            decorated.append(word);
        }
        passage.replaceChildren(decorated);
    }

    async function initialize() {
        const response = await fetch(manifestURL);
        if (!response.ok) return;

        const {demo, entries} = await response.json();
        if (!entries || !Object.keys(entries).length) return;

        // A word that crosses a tag boundary, e.g. <a>arXiv:2605.26222</a>., comes in pieces
        // (data-ink-part="1/2", "2/2"). Its image goes in the first piece; the rest are hidden.
        const pieces = [];
        for (const passage of passages) {
            if (!passage.dataset.inkPart) continue;
            const [number, total] = passage.dataset.inkPart.split("/").map(Number);
            if (number === 1) pieces.push({parts: [], total});
            const word = pieces.at(-1);
            if (word && word.parts.length === number - 1) word.parts.push(passage);
        }
        const split = pieces.flatMap(({parts, total}) => {
            const [first, ...rest] = parts;
            if (parts.length !== total || rest.some(part => part.dataset.ink !== first.dataset.ink ||
                    part.dataset.inkWords !== first.dataset.inkWords)) {
                return [];
            }
            const start = Number(first.dataset.inkWords.split(":")[0]);
            const word = entries[first.dataset.ink]?.words?.[start];
            const texts = parts.map(part => part.textContent);
            if (!word || word.text !== texts.join("") ||
                (!demo && (!word.src || !Number.isFinite(word.width) || word.width <= 0))) {
                return [];
            }
            return [{first, rest, texts, word, id: first.dataset.ink, start}];
        });

        const matches = passages.flatMap(passage => {
            if (passage.dataset.inkPart) return [];
            const entry = entries[passage.dataset.ink];
            const original = passage.textContent;
            const tokens = original.match(/\S+/g) || [];
            if (!Array.isArray(entry?.words)) return [];
            const [start, end] = passage.dataset.inkWords.split(":").map(Number);
            const words = entry.words.slice(start, end);
            // Words without src have no ink and stay typed; a passage needs at least one with ink.
            if (words.length !== tokens.length ||
                words.some((word, i) => word.text !== tokens[i] ||
                    (!demo && word.src && (!Number.isFinite(word.width) || word.width <= 0))) ||
                (!demo && !words.some(word => word.src))) {
                return [];
            }
            return [{passage, original, words, id: passage.dataset.ink, start}];
        });

        function apply(enabled) {
            toggle.setAttribute("aria-checked", String(enabled));
            for (const {passage, original, words, id, start} of matches) {
                if (enabled) {
                    decorate(passage, original, words, demo, id, start);
                } else {
                    passage.textContent = original;
                }
                passage.classList.toggle("handwriting-passage", enabled);
            }
            for (const {first, rest, texts, word, id, start} of split) {
                if (enabled) {
                    decorate(first, texts[0], [word], demo, id, start);
                } else {
                    first.textContent = texts[0];
                }
                first.classList.toggle("handwriting-passage", enabled);
                // The rest of the word is in the image: hidden, but still there to copy and read.
                rest.forEach(part => part.classList.toggle("handwriting-hidden-part", enabled));
            }
        }

        toggle.querySelector(".handwriting-demo-badge").hidden = !demo;
        toggle.hidden = false;
        let refreshMarks = () => {};
        if (debug) {
            document.documentElement.classList.add("handwriting-debug");
            marks = readMarks();
            refreshMarks = showLegend();
        }
        let enabled = debug || readPreference();
        apply(enabled);
        refreshMarks();
        toggle.addEventListener("click", () => {
            enabled = !enabled;
            apply(enabled);
            refreshMarks();
            savePreference(enabled);
        });
    }

    initialize().catch(() => {
        // The original text stays visible if the manifest cannot be loaded.
    });
})();
