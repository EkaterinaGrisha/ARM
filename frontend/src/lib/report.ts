import type {
  BBox,
  Discrepancy,
  DocumentInfo,
  Extracted,
  FindingSide,
  PartRecord,
  Report,
  SourceRef,
  Specification,
  TitleField,
  TreeNode,
} from "../api/types";
import { extractedText, rowQuantity } from "./format";
import { DISCREPANCY_TYPES, PARAMETER_CATEGORY, TITLE_FIELD_LABELS } from "./labels";

/** How sure the core is of a value: `review` — check it by the sheet, `conflict` — sources gave different values. */
export type Mark = "review" | "conflict";

/** A value of the report tied to a region of a page, for the document viewer. */
export interface SourceEntry {
  key: string;
  group: string;
  label: string;
  value: string;
  source: SourceRef;
  mark?: Mark;
}

/** The worst mark of the values: a conflict outweighs a value to check. */
export function markOf(...statuses: (string | null | undefined)[]): Mark | undefined {
  if (statuses.includes("conflict")) return "conflict";
  if (statuses.includes("low_confidence")) return "review";
  return undefined;
}

export interface ReportIndex {
  docs: Map<string, DocumentInfo>;
  parts: Map<string, PartRecord>;
  specs: Map<string, Specification>;
  discrepancies: Map<string, Discrepancy>;
  nodes: Map<string, TreeNode>;
  sourcesByDoc: Map<string, SourceEntry[]>;
  docsByDesignation: Map<string, DocumentInfo[]>;
}

export function sameBox(a: BBox | null | undefined, b: BBox | null | undefined, eps = 0.002): boolean {
  if (!a || !b) return false;
  return a.every((v, i) => Math.abs(v - b[i]) <= eps);
}

export function buildIndex(report: Report): ReportIndex {
  const sourcesByDoc = new Map<string, SourceEntry[]>();
  let n = 0;
  const push = (group: string, label: string, value: string, source: SourceRef | null | undefined, mark?: Mark) => {
    if (!source || !source.document_id) return;
    const list = sourcesByDoc.get(source.document_id) ?? [];
    list.push({ key: `s${n++}`, group, label, value, source, mark });
    sourcesByDoc.set(source.document_id, list);
  };
  const pushExtracted = (group: string, label: string, ex: Extracted | null | undefined) => {
    if (ex?.source) push(group, label, extractedText(ex) || ex.raw || "", ex.source, markOf(ex.status));
  };

  for (const part of report.parts) {
    for (const [field, ex] of Object.entries(part.title_block) as [TitleField, Extracted | null][]) {
      pushExtracted("Основная надпись", TITLE_FIELD_LABELS[field] ?? field, ex);
    }
    part.requirements.forEach((req, i) => pushExtracted("Технические требования", `п. ${i + 1}`, req));
    for (const p of part.parameters) {
      push("Параметры", PARAMETER_CATEGORY[p.category] ?? p.category, p.name, p.source, markOf(p.status));
    }
  }
  for (const spec of report.specifications) {
    pushExtracted("Основная надпись", "Обозначение", spec.designation);
    pushExtracted("Основная надпись", "Наименование", spec.name);
    pushExtracted("Основная надпись", "Литера", spec.litera);
    pushExtracted("Основная надпись", "Изм.", spec.revision);
    for (const row of spec.rows) {
      const label = row.position?.value ? `Поз. ${row.position.value}` : (row.section ?? "Строка");
      const value = [extractedText(row.designation), extractedText(row.name), rowQuantity(row) && `× ${rowQuantity(row)}`]
        .filter(Boolean)
        .join(" ");
      const cells = [row.position, row.designation, row.name, row.quantity];
      push("Спецификация", label, value, row.source, markOf(...cells.map((c) => c?.status)));
    }
  }
  for (const d of report.discrepancies) {
    const type = DISCREPANCY_TYPES[d.type]?.label ?? d.type;
    for (const side of sidesOf(d)) {
      push("Расхождения", `${type}: ${side.role}`, `${side.field}: ${side.value ?? "нет"}`, side.source);
    }
    for (const s of otherSources(d)) push("Расхождения", type, d.designation ?? d.title, s);
  }

  const nodes = new Map<string, TreeNode>();
  walkTree(report.tree, (node) => nodes.set(node.id, node));

  const docsByDesignation = new Map<string, DocumentInfo[]>();
  for (const doc of report.documents) {
    if (!doc.designation) continue;
    const list = docsByDesignation.get(doc.designation) ?? [];
    list.push(doc);
    docsByDesignation.set(doc.designation, list);
  }

  return {
    docs: new Map(report.documents.map((d) => [d.id, d])),
    parts: new Map(report.parts.map((p) => [p.document_id, p])),
    specs: new Map(report.specifications.map((s) => [s.document_id, s])),
    discrepancies: new Map(report.discrepancies.map((d) => [d.id, d])),
    nodes,
    sourcesByDoc,
    docsByDesignation,
  };
}

export function walkTree(nodes: TreeNode[], fn: (node: TreeNode, depth: number, parent: TreeNode | null) => void, depth = 0, parent: TreeNode | null = null): void {
  for (const node of nodes) {
    fn(node, depth, parent);
    walkTree(node.children, fn, depth + 1, node);
  }
}

/** The nodes that meet the condition, with their ancestors. */
export function filterTree(nodes: TreeNode[], pred: (node: TreeNode) => boolean): TreeNode[] {
  const result: TreeNode[] = [];
  for (const node of nodes) {
    const children = filterTree(node.children, pred);
    if (pred(node) || children.length) result.push({ ...node, children });
  }
  return result;
}

export function branchIds(nodes: TreeNode[]): string[] {
  const ids: string[] = [];
  walkTree(nodes, (n) => n.children.length && ids.push(n.id));
  return ids;
}

export function matchesQuery(query: string, ...values: (string | null | undefined)[]): boolean {
  const q = query.trim().toLowerCase().replace(/ё/g, "е");
  if (!q) return true;
  return values.some((v) => v && v.toLowerCase().replace(/ё/g, "е").includes(q));
}

/** The formats of the sheets of a document by its pages, each once. */
export function sheetFormats(doc: DocumentInfo): string {
  return [...new Set(doc.pages.map((p) => p.format).filter(Boolean))].join(", ");
}

export function problemDocuments(report: Report): DocumentInfo[] {
  return report.documents.filter((d) => d.status !== "ok");
}

/** The files of a document kept one sheet per file (`sheet_of`, contract 1.4): the first sheet, then the later ones by
 * number. A document in one file has itself only. */
export function sheetFiles(docs: DocumentInfo[], docId: string): DocumentInfo[] {
  const doc = docs.find((d) => d.id === docId);
  if (!doc) return [];
  const first = doc.sheet_of ?? doc.id;
  const later = docs.filter((d) => d.sheet_of === first).sort((a, b) => (a.sheet ?? Infinity) - (b.sheet ?? Infinity));
  return [...docs.filter((d) => d.id === first), ...later];
}

export interface SheetPage {
  docId: string;
  page: number;
  sheet: number | null;
}

/** The pages of a document across its files, in order: the file, the page in it and the number of the sheet when known. */
export function sheetPages(files: DocumentInfo[]): SheetPage[] {
  return files.flatMap((f) =>
    Array.from({ length: Math.max(1, f.pages.length) }, (_, i) => ({ docId: f.id, page: i + 1, sheet: f.sheet ? f.sheet + i : null })),
  );
}

/** The sides a finding compares; a report before 1.15 has none. */
export function sidesOf(d: Discrepancy): FindingSide[] {
  return d.sides ?? [];
}

/** The sources of a finding on sheets no side of it shows, as the parts of an assembly whose masses add up: the row
 * of a side and the cell of it are one place to the technologist. */
export function otherSources(d: Discrepancy): SourceRef[] {
  const sides = sidesOf(d).flatMap((side) => (side.source ? [side.source] : []));
  return d.sources.filter((s) => !sides.some((side) => side.document_id === s.document_id && side.page === s.page));
}
