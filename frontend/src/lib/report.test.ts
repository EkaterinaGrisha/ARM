import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import type { DocumentInfo, Parameter, Report, SpecRow, TreeNode } from "../api/types";
import { formatBytes, parameterValue, plural, rowQuantity } from "./format";
import {
  branchIds,
  buildIndex,
  filterTree,
  markOf,
  matchesQuery,
  otherSources,
  sameBox,
  sheetFiles,
  sheetFormats,
  sheetPages,
  sidesOf,
} from "./report";

const demo = JSON.parse(readFileSync(new URL("../../public/demo/report.json", import.meta.url), "utf-8")) as Report;

const node = (id: string, designation: string, children: TreeNode[] = [], status: TreeNode["status"] = "ok"): TreeNode => ({
  id,
  designation,
  name: designation,
  kind: children.length ? "assembly" : "part",
  drawing_document_ids: [],
  discrepancy_ids: [],
  status,
  children,
});

describe("дерево изделия", () => {
  const tree = [node("1", "А.000", [node("2", "А.100", [node("3", "А.101", [], "missing")]), node("4", "А.001")])];

  it("фильтр сохраняет предков найденного узла", () => {
    const filtered = filterTree(tree, (n) => n.status === "missing");
    expect(filtered).toHaveLength(1);
    expect(filtered[0].children.map((c) => c.id)).toEqual(["2"]);
    expect(filtered[0].children[0].children.map((c) => c.id)).toEqual(["3"]);
  });

  it("собирает идентификаторы раскрываемых узлов", () => {
    expect(branchIds(tree)).toEqual(["1", "2"]);
  });
});

describe("индекс отчёта", () => {
  const index = buildIndex(demo);

  it("каждое значение с источником попадает в список своего документа", () => {
    const part = demo.parts.find((p) => p.parameters.length)!;
    const entries = index.sourcesByDoc.get(part.document_id) ?? [];
    expect(entries.some((e) => e.group === "Основная надпись" && e.label === "Обозначение")).toBe(true);
    expect(entries.filter((e) => e.group === "Параметры")).toHaveLength(part.parameters.filter((p) => p.source).length);
  });

  it("область стороны находки подписана ролью стороны на листе своего документа", () => {
    const name = demo.discrepancies.find((d) => d.rule_id === "B1.NAME.001")!;
    for (const side of sidesOf(name)) {
      const entries = index.sourcesByDoc.get(side.source!.document_id) ?? [];
      expect(entries.some((e) => e.group === "Расхождения" && e.label.endsWith(`: ${side.role}`))).toBe(true);
    }
    expect(sidesOf(name).map((side) => side.role)).toEqual(["Спецификация", "Чертёж детали"]);
    expect(otherSources(name)).toEqual([]);
  });

  it("находка отчёта до версии 1.15 обходится без сторон", () => {
    const old = { ...demo.discrepancies[0], sides: undefined } as unknown as Report["discrepancies"][number];
    expect(sidesOf(old)).toEqual([]);
    expect(otherSources(old)).toEqual(old.sources);
  });

  it("значение, которое ядро отметило «проверить», несёт отметку на листе", () => {
    const entries = [...index.sourcesByDoc.values()].flat().filter((e) => e.group === "Основная надпись");
    const marked = demo.parts.flatMap((p) => Object.values(p.title_block)).filter((ex) => ex?.source && ex.status === "low_confidence");
    expect(marked.length).toBeGreaterThan(0);
    expect(entries.filter((e) => e.mark === "review").length).toBeGreaterThanOrEqual(marked.length);
    expect(markOf("ok", "low_confidence")).toBe("review");
    expect(markOf("low_confidence", "conflict")).toBe("conflict");
    expect(markOf("ok", null)).toBeUndefined();
  });

  it("находит документы по обозначению", () => {
    expect(index.docsByDesignation.get("АРМ.303411.201")).toHaveLength(2);
  });

  it("узлы дерева индексируются по id", () => {
    const missing = [...index.nodes.values()].filter((n) => n.status === "missing");
    expect(missing.map((n) => n.designation).sort()).toEqual(["АРМ.303411.004", "АРМ.303411.103", "АРМ.303411.300"]);
  });
});

describe("форматирование", () => {
  it("значения параметров", () => {
    const base = { id: "p", category: "hardness", name: "HRC", text: "", general: false, critical: false } as Parameter;
    expect(parameterValue({ ...base, value_min: 58, value_max: 62, unit: "HRC" })).toBe("58…62 HRC");
    expect(parameterValue({ ...base, value: 0.8, unit: "мкм" })).toBe("0,8 мкм");
    expect(parameterValue(base)).toBe("—");
    const fit = { ...base, category: "dimension_tolerance", value: 40, value_min: 40, value_max: 40.025, unit: "мм" } as Parameter;
    expect(parameterValue({ ...fit, lower_deviation: 0, upper_deviation: 0.025 })).toBe("40 +0,025/0 мм");
    expect(parameterValue({ ...fit, lower_deviation: -0.016, upper_deviation: 0 })).toBe("40 0/−0,016 мм");
  });

  it("склонение и размеры", () => {
    expect(plural(1, "файл", "файла", "файлов")).toBe("файл");
    expect(plural(3, "файл", "файла", "файлов")).toBe("файла");
    expect(plural(11, "файл", "файла", "файлов")).toBe("файлов");
    expect(formatBytes(1536)).toBe("1,5 КБ");
  });

  it("поиск без учёта регистра и ё", () => {
    expect(matchesQuery("колесный", "Редуктор колёсный")).toBe(true);
    expect(matchesQuery("", null)).toBe(true);
    expect(matchesQuery("вал", "Корпус")).toBe(false);
  });

  it("сравнение областей с допуском", () => {
    expect(sameBox([0.1, 0.1, 0.2, 0.2], [0.1001, 0.1, 0.2, 0.2])).toBe(true);
    expect(sameBox([0.1, 0.1, 0.2, 0.2], [0.2, 0.1, 0.3, 0.2])).toBe(false);
  });
});

describe("форматы листов", () => {
  const page = (number: number, format?: string | null) => ({ number, width: 595, height: 842, unit: "pt" as const, has_text: true, format });
  const doc = { ...demo.documents[0], pages: [page(1, "A3"), page(2, "A4"), page(3, "A3"), page(4, null)] };

  it("перечисляет форматы страниц по одному разу", () => {
    expect(sheetFormats(doc)).toBe("A3, A4");
    expect(sheetFormats({ ...doc, pages: [page(1)] })).toBe("");
  });
});

describe("количество строки спецификации", () => {
  it("у групповой по варианту Б — по исполнениям, у единичной — одно", () => {
    const group: SpecRow = { id: "r1", quantities: { "–": { value: 2 }, "01": { value: "×" } } };
    expect(rowQuantity(group)).toBe("–: 2; 01: ×");
    expect(rowQuantity({ id: "r2", quantities: {}, quantity: { value: 3 } })).toBe("3");
  });

  it("у переменных данных по варианту А — с номером исполнения", () => {
    expect(rowQuantity({ id: "r3", quantities: {}, variant: "01", quantity: { value: 2 } })).toBe("01: 2");
    expect(rowQuantity({ id: "r4", quantities: {}, variant: "01" })).toBe("");
  });
});

describe("документ по листу в файле", () => {
  const file = (id: string, sheet: number | null, sheet_of: string | null, pages = 1): DocumentInfo =>
    ({ id, file_name: `${id}.jpg`, path: `${id}.jpg`, sheet, sheet_of, pages: Array.from({ length: pages }, () => ({})) }) as unknown as DocumentInfo;
  const docs = [file("c", 3, "a"), file("x", null, null, 2), file("a", 1, null), file("b", 2, "a")];

  it("файлы идут от первого листа по номерам, с любого из них", () => {
    expect(sheetFiles(docs, "b").map((d) => d.id)).toEqual(["a", "b", "c"]);
    expect(sheetFiles(docs, "a").map((d) => d.id)).toEqual(["a", "b", "c"]);
    expect(sheetFiles(docs, "x").map((d) => d.id)).toEqual(["x"]);
  });

  it("страницы всех файлов по порядку, с номерами листов", () => {
    expect(sheetPages(sheetFiles(docs, "c"))).toEqual([
      { docId: "a", page: 1, sheet: 1 },
      { docId: "b", page: 1, sheet: 2 },
      { docId: "c", page: 1, sheet: 3 },
    ]);
    expect(sheetPages(sheetFiles(docs, "x")).map((p) => p.page)).toEqual([1, 2]);
  });
});
