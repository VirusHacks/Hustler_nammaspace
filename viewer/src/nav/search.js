// Offline fuzzy search over POIs and rooms/zones (Architecture 5.6: Fuse.js over name, aliases, category and room).
// Exact label matches (case-insensitive) always rank first; Fuse handles partial queries and small spelling
// mistakes. Pure: no DOM.
import Fuse from "fuse.js";
import { isRoom } from "./pois.js";

/** @typedef {import("./pois.js").Poi} Poi */
/**
 * @typedef {object} SearchEntry
 * @property {string} id
 * @property {"poi" | "room"} kind
 * @property {string} label primary searchable name (D-POI POI-2)
 * @property {string[]} aliases
 * @property {string} category
 * @property {string} roomName display name of the POI's room/zone ("" if none)
 * @property {string} subtitle disambiguation shown under the label
 */
/** @typedef {{ entry: SearchEntry, score: number, exact: boolean }} SearchResult */

/** @param {string} s */
const norm = (s) => s.normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().trim().replace(/\s+/g, " ");
/** @param {string} s */
const titleCase = (s) => s.charAt(0).toUpperCase() + s.slice(1);

/**
 * Build the search index for a scene's merged POIs.
 * @param {Poi[]} pois
 */
export function createSearchIndex(pois) {
  const byId = new Map(pois.map((p) => [p.id, p]));
  /** @type {SearchEntry[]} */
  const entries = pois.map((p) => {
    const room = p.room ? byId.get(p.room) ?? pois.find((r) => isRoom(r) && r.label === p.room) : undefined;
    const roomName = room ? room.label : p.room ?? "";
    const kind = isRoom(p) ? "room" : "poi";
    return { id: p.id, kind, label: p.label, aliases: p.aliases ?? [], category: p.category ?? "", roomName, subtitle: "" };
  });
  // Disambiguate duplicate labels with room, then category, then id.
  const counts = new Map();
  for (const e of entries) counts.set(norm(e.label), (counts.get(norm(e.label)) ?? 0) + 1);
  for (const e of entries) {
    const parts = [e.kind === "room" ? titleCase(e.category || "room") : e.category && titleCase(e.category), e.roomName && e.kind !== "room" ? e.roomName : ""].filter(Boolean);
    e.subtitle = parts.join(" · ");
    if (counts.get(norm(e.label)) > 1 && !e.subtitle) e.subtitle = e.id;
  }
  const fuse = new Fuse(entries, {
    keys: [{ name: "label", weight: 0.6 }, { name: "aliases", weight: 0.2 }, { name: "category", weight: 0.1 }, { name: "roomName", weight: 0.1 }],
    includeScore: true, ignoreLocation: true, threshold: 0.38, minMatchCharLength: 1,
  });

  /**
   * Ranked results for a query (empty query -> no results).
   * @param {string} query @param {number} [limit]
   * @returns {SearchResult[]}
   */
  function search(query, limit = 8) {
    const q = norm(query);
    if (!q) return [];
    const exact = entries.filter((e) => norm(e.label) === q || e.aliases.some((a) => norm(a) === q));
    exact.sort((a, b) => Number(norm(b.label) === q) - Number(norm(a.label) === q) || a.label.localeCompare(b.label) || a.id.localeCompare(b.id));
    const seen = new Set(exact.map((e) => e.id));
    /** @type {SearchResult[]} */
    const out = exact.map((entry) => ({ entry, score: 0, exact: true }));
    for (const r of fuse.search(q)) {
      if (seen.has(r.item.id)) continue;
      seen.add(r.item.id);
      out.push({ entry: r.item, score: r.score ?? 1, exact: false });
    }
    return out.slice(0, limit);
  }
  return { entries, search };
}
