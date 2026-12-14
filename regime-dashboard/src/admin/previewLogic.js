// Visualização (Marketing): abas e formatos. Lógica pura; a aba, o formato e a data ficam na URL.
import { parseEnum, parseIsoDate } from "../utils/urlState.js";

export const PREVIEW_TABS = [
    { key: "win", label: "Índice (WIN)", asset: "WIN" },
    { key: "wdo", label: "Dólar (WDO)", asset: "WDO" },
    { key: "video", label: "Vídeo 08:30", asset: "" },
];

export const PREVIEW_FORMATS = [
    { key: "FEED", label: "Feed 4:5" },
    { key: "STORIES", label: "Stories 9:16" },
    { key: "CAROUSEL_1", label: "Carrossel 1" },
    { key: "CAROUSEL_2", label: "Carrossel 2" },
];

export const readPreviewTab = (v) => parseEnum(v, PREVIEW_TABS.map((t) => t.key), "win");
export const readPreviewFormat = (v) => parseEnum(v, PREVIEW_FORMATS.map((f) => f.key), "FEED");
export const readPreviewDate = parseIsoDate;

export const previewAsset = (tab) => PREVIEW_TABS.find((t) => t.key === tab)?.asset || "";

/** Nome do arquivo baixado: ativo, data e formato (ex.: win-2026-12-11-feed.png). */
export function previewFileName(asset, date, format) {
    const d = parseIsoDate(date) || "sem-data";
    return `${String(asset || "card").toLowerCase()}-${d}-${String(format || "FEED").toLowerCase().replace("_", "")}.png`;
}
