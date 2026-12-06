"""Report contract: the format of ``report.json`` for a checked doc set.

The contract between the pipeline (blocks 1 and 2), the API and the web UI. Any pipeline that
writes ``report.json`` in this format plugs into the web UI without frontend changes. Unknown fields are rejected,
so a typo does not pass silently; a pipeline keeps data of its own in ``Report.extensions``.

Class docstrings and field descriptions are published in the JSON Schema (``docs/report.schema.json``)
for integrators, so they stay in Russian like other user-facing strings.
"""

from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

SCHEMA_VERSION = "1.15"

ExtractionMethod = Literal["text_layer", "ocr", "vlm", "llm", "filename", "rule", "manual"]
DocumentKind = Literal["specification", "assembly_drawing", "part_drawing", "drawing", "other", "unknown"]
DocumentStatus = Literal[
    "ok", "warning", "damaged", "unreadable", "blank", "foreign", "unsupported", "encrypted", "duplicate_file"
]
ExtractedStatus = Literal["ok", "low_confidence", "missing", "conflict"]
DocumentOrigin = Literal["vector", "scan", "mixed", "unknown"]
NodeKind = Literal["kit", "assembly", "part", "standard", "other_item", "material", "document", "unknown"]
NodeStatus = Literal["ok", "missing", "warning", "not_required"]
DiscrepancyType = Literal[
    "missing_drawing",
    "orphan_drawing",
    "name_mismatch",
    "duplicate_designation",
    "revision_mismatch",
    "missing_specification",
    "sheets_missing",
    "format_mismatch",
    "section_mismatch",
    "position_anomaly",
    "first_use_mismatch",
    "mass_mismatch",
]
Severity = Literal["high", "medium", "low"]
ParameterCategory = Literal[
    "dimension_tolerance",
    "general_tolerance",
    "roughness",
    "geometric",
    "heat_treatment",
    "hardness",
    "coating",
    "other",
]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRef(Model):
    """Откуда получено значение: документ, страница и область страницы."""

    document_id: str
    page: int = Field(1, description="Номер страницы, начиная с 1")
    bbox: tuple[float, float, float, float] | None = Field(
        None, description="Область [x0, y0, x1, y1] в долях ширины/высоты страницы, начало — левый верхний угол"
    )
    text: str | None = Field(None, description="Исходный распознанный текст")
    method: ExtractionMethod | None = None
    confidence: float | None = Field(None, ge=0, le=1)
    engine: str | None = Field(None, description="Движок, прочитавший текст: pdfium, tesseract… С версии 1.1")
    engine_version: str | None = Field(None, description="Версия движка. С версии 1.1")


class Extracted(Model):
    """Извлечённое значение с прослеживаемостью."""

    value: str | float | int | None = None
    raw: str | None = None
    confidence: float | None = Field(None, ge=0, le=1)
    status: ExtractedStatus | None = Field(
        None,
        description=(
            "ok — значение принято; low_confidence — проверить по документу; missing — значение не найдено; "
            "conflict — источники дают разные значения. С версии 1.2"
        ),
    )
    source: SourceRef | None = None
    # the reading a conflict did not keep, for the checks of this run: the report keeps it in the notes of the document
    _other_reading: str | None = PrivateAttr(None)
    # OCR and the model read the value the same, for the checks of this run: the report shows it by the confidence
    _agreed: bool = PrivateAttr(False)

    @property
    def other_reading(self) -> str | None:
        return self._other_reading if self.status == "conflict" else None

    @other_reading.setter
    def other_reading(self, text: str | None) -> None:
        self._other_reading = text

    @property
    def agreed(self) -> bool:
        return self._agreed

    @agreed.setter
    def agreed(self, agreed: bool) -> None:
        self._agreed = agreed


class PageInfo(Model):
    """Страница файла. Ширина и высота 0 — страница не открылась, размер неизвестен."""

    number: int
    width: float
    height: float
    unit: Literal["pt", "px"] = "pt"
    has_text: bool = False
    format: str | None = Field(
        None,
        description=(
            "Формат листа по ГОСТ 2.301 по размеру страницы: A4, A3, A4x3…; нет — размер не подходит "
            "ни к одному формату или неизвестен. С версии 1.3"
        ),
    )
    problem: str | None = Field(
        None, description="Почему страница не прочитана или не разобрана; остальные страницы обработаны. С версии 1.3"
    )


class DocumentInfo(Model):
    id: str
    file_name: str
    path: str = Field(description="Путь относительно корня комплекта")
    first_page: int | None = Field(
        None,
        description=(
            "Страница файла, с которой начинается документ, когда документ не первый в файле: в одном PDF лежат "
            "сборочный чертёж и его спецификация. Пусто у документа с первой страницы файла. Размер и sha256 — "
            "файла. С версии 1.13"
        ),
    )
    size_bytes: int = 0
    media_type: str | None = None
    sha256: str | None = None
    pages: list[PageInfo] = []
    kind: DocumentKind = "unknown"
    origin: DocumentOrigin = "unknown"
    status: DocumentStatus = "ok"
    problem: str | None = Field(None, description="Пояснение для проблемных файлов")
    designation: str | None = None
    name: str | None = None
    sheet: int | None = Field(
        None,
        description=(
            "Номер листа документа, с которого начинается файл: по основной надписи, иначе по номеру в скобках "
            "в конце имени файла. С версии 1.4"
        ),
    )
    sheet_of: str | None = Field(
        None,
        description=(
            "Файл — последующий лист документа, начатого в файле с этим id; спецификация и запись детали — "
            "по тому файлу. Пусто у первого листа и у документа в одном файле. С версии 1.4"
        ),
    )
    title_block: TitleBlock | None = Field(
        None,
        description=(
            "Основная надпись документа вида `other` — пояснительной записки, ведомости, технических условий: "
            "обозначение, наименование, литера с доказательствами. У чертежа она в записи детали, у спецификации — "
            "в спецификации. С версии 1.10"
        ),
    )
    notes: list[str] = []


class TitleBlock(Model):
    """Поля основной надписи (ГОСТ 2.104)."""

    designation: Extracted | None = None
    name: Extracted | None = None
    material: Extracted | None = None
    mass: Extracted | None = None
    scale: Extracted | None = None
    litera: Extracted | None = None
    revision: Extracted | None = Field(None, description="Номер последнего изменения")
    archive_number: Extracted | None = None
    first_use: Extracted | None = Field(None, description="Первое применение")
    sheet: Extracted | None = None
    sheets: Extracted | None = None
    format: Extracted | None = None


class Parameter(Model):
    """Параметр технических требований в единой структуре."""

    id: str
    category: ParameterCategory
    name: str = Field(description="Короткое имя: Ra, Ø50k6, Твёрдость, Покрытие…")
    text: str = Field(description="Исходный текст требования")
    value: float | None = None
    value_min: float | None = None
    value_max: float | None = None
    unit: str | None = None
    qualifier: str | None = Field(None, description="Поле допуска (H7), шкала (HRC), базы, вид ТО…")
    it_grade: int | None = None
    lower_deviation: float | None = Field(
        None,
        description=(
            "Нижнее предельное отклонение размера, мм: из поля допуска по ГОСТ 25346 (Ø40H7 → 0) или из записи «±»; "
            "`value_min` — наименьший предельный размер. С версии 1.9"
        ),
    )
    upper_deviation: float | None = Field(
        None,
        description=(
            "Верхнее предельное отклонение размера, мм (Ø40H7 → +0,025); `value_max` — наибольший предельный размер. "
            "С версии 1.9"
        ),
    )
    general: bool = Field(False, description="Общее требование (неуказанные отклонения, шероховатость остального)")
    critical: bool = False
    source: SourceRef | None = None
    confidence: float | None = Field(None, ge=0, le=1)
    status: Literal["ok", "low_confidence"] | None = Field(
        None,
        description=(
            "`low_confidence` — проверить по документу: способ чтения и уверенность параметра по правилу `review`, "
            "как у извлечённых значений. С версии 1.12"
        ),
    )


class PartRecord(Model):
    """Извлечённые данные одного чертежа."""

    document_id: str
    designation: str | None = None
    name: str | None = None
    kind: DocumentKind = "part_drawing"
    title_block: TitleBlock = TitleBlock()
    requirements: list[Extracted] = Field([], description="Пункты технических требований")
    parameters: list[Parameter] = []
    variants: list[Extracted] = Field(
        [],
        description=(
            "Исполнения детали, которые чертёж показывает надписью «X-10 – зеркально» или таблицей исполнений: "
            "обозначение исполнения и область надписи. Позиция такого исполнения в спецификации закрыта этим "
            "чертежом. С версии 1.14"
        ),
    )


class SpecRow(Model):
    id: str
    section: str | None = None
    format: Extracted | None = None
    zone: Extracted | None = None
    position: Extracted | None = None
    designation: Extracted | None = None
    name: Extracted | None = None
    quantity: Extracted | None = None
    quantities: dict[str, Extracted] = Field(
        {},
        description=(
            "Количество по исполнениям групповой спецификации по варианту Б ГОСТ 2.113, вместо `quantity`: номер "
            "исполнения из подзаголовка графы «Кол. на исполн.» («–» — базовое, «01», «02»…) → количество, у документа "
            "«×». Исполнения без количества в строке нет. С версии 1.6"
        ),
    )
    variant: str | None = Field(
        None,
        description=(
            "Исполнение, к переменным данным которого относится строка групповой спецификации по варианту А "
            "ГОСТ 2.113: номер из заголовка с обозначением исполнения над строкой («–» — базовое, «01», «02»…). "
            "Пусто у постоянных данных и у единичной спецификации. С версии 1.7"
        ),
    )
    note: Extracted | None = None
    source: SourceRef | None = None


class Specification(Model):
    document_id: str
    designation: Extracted | None = None
    name: Extracted | None = None
    litera: Extracted | None = None
    revision: Extracted | None = None
    sheets: Extracted | None = Field(None, description="«Листов» основной надписи первого листа. С версии 1.4")
    first_use: Extracted | None = Field(
        None, description="«Перв. примен.» первого листа: обозначение, где изделие записано впервые. С версии 1.8"
    )
    variants: list[str] = Field(
        [],
        description=(
            "Номера исполнений групповой спецификации ГОСТ 2.113: по варианту Б — в порядке граф, по варианту А — "
            "в порядке заголовков переменных данных; «–» — базовое, затем «01», «02»…; обозначение исполнения — "
            "обозначение спецификации с «-01». Пусто у единичной. С версии 1.6, вариант А — с версии 1.7"
        ),
    )
    rows: list[SpecRow] = []


class TreeNode(Model):
    id: str
    designation: str | None = None
    name: str | None = None
    kind: NodeKind = "unknown"
    section: str | None = None
    position: str | None = None
    quantity: float | None = None
    total_quantity: float | None = Field(None, description="Количество на изделие верхнего уровня")
    spec_document_id: str | None = None
    drawing_document_ids: list[str] = []
    status: NodeStatus = "ok"
    discrepancy_ids: list[str] = []
    children: list[TreeNode] = []


class FindingSide(Model):
    """Одна из сравниваемых сторон находки: в каком документе, где и что записано. С версии 1.15"""

    role: str = Field(description="Сторона: «Спецификация», «Чертёж», «Сборочная единица», «Комплект»")
    document_id: str | None = Field(None, description="Документ стороны; у стороны «Комплект» его нет")
    where: str | None = Field(
        None, description="Документ и место: «спецификация АРМ.303411.000, раздел «Детали», поз. 4»"
    )
    field: str | None = Field(None, description="Графа или поле: «Наименование», «Литера», «Формат»")
    value: str | None = Field(None, description="Что записано; пусто, если документа или значения нет")
    source: SourceRef | None = Field(None, description="Область значения на листе, способ чтения и уверенность")


class Discrepancy(Model):
    id: str
    rule_id: str | None = Field(
        None,
        pattern=r"^[A-Z][A-Z0-9]*\.[A-Z][A-Z0-9_]*\.\d{3}$",
        description="Правило, которое нашло расхождение: B1.NAME.001… С версии 1.2",
    )
    type: DiscrepancyType
    severity: Severity = "medium"
    designation: str | None = None
    title: str
    message: str
    expected: str | None = None
    actual: str | None = None
    document_ids: list[str] = []
    tree_node_ids: list[str] = []
    sources: list[SourceRef] = []
    sides: list[FindingSide] = Field(
        [],
        description="Сравниваемые стороны: что записано в каждом документе и где. С версии 1.15",
    )
    preliminary: bool = Field(
        False,
        description=(
            "Предварительное: в комплекте есть документы без прочитанного обозначения, и искомый может быть среди "
            "них; они перечислены в сообщении и в `document_ids`. С версии 1.8"
        ),
    )


class CriticalParameter(Model):
    id: str
    document_id: str
    designation: str | None = None
    part_name: str | None = None
    parameter_id: str | None = None
    category: ParameterCategory
    text: str
    rule: str = Field(description="Код правила отбора")
    reason: str = Field(description="Обоснование для технолога")
    score: float = Field(0.5, ge=0, le=1)
    source: SourceRef | None = None


class QualityMetric(Model):
    block: Literal["completeness", "extraction"]
    name: str
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    accuracy: float | None = None
    support: int | None = None


class ErrorCase(Model):
    block: Literal["completeness", "extraction"]
    kind: Literal["false_positive", "false_negative", "wrong_value"]
    title: str
    description: str = ""
    document_id: str | None = None


class QualityReport(Model):
    dataset: str = ""
    methodology: str = ""
    metrics: list[QualityMetric] = []
    errors: list[ErrorCase] = []
    limitations: list[str] = []


class LogEntry(Model):
    level: Literal["info", "warning", "error"] = "info"
    message: str
    document_id: str | None = None


class EngineInfo(Model):
    """Движок или библиотека, от которых зависит результат, и их версия. С версии 1.1."""

    name: str
    version: str | None = None


class KitInfo(Model):
    id: str
    name: str
    root_designation: str | None = None
    root_name: str | None = None
    created_at: str | None = None
    processed_at: str | None = None
    duration_sec: float | None = None
    pipeline_name: str | None = None
    pipeline_version: str | None = None
    engines: list[EngineInfo] = Field([], description="Движки и библиотеки с версиями. С версии 1.1")
    config_sha256: str | None = Field(
        None, description="SHA-256 настроек configs/*.yaml, с которыми получен отчёт. С версии 1.1"
    )


class Summary(Model):
    documents_total: int = 0
    documents_by_status: dict[str, int] = {}
    documents_by_kind: dict[str, int] = {}
    specifications: int = 0
    drawings: int = 0
    tree_items: int = 0
    parts: int = 0
    parameters: int = 0
    discrepancies_total: int = 0
    discrepancies_by_type: dict[str, int] = {}
    critical_parameters: int = 0
    completeness_ratio: float | None = Field(None, description="Доля позиций, требующих чертежа, для которых он найден")


class Report(Model):
    schema_version: str = SCHEMA_VERSION
    kit: KitInfo
    summary: Summary = Summary()
    documents: list[DocumentInfo] = []
    specifications: list[Specification] = []
    tree: list[TreeNode] = []
    discrepancies: list[Discrepancy] = []
    parts: list[PartRecord] = []
    critical_parameters: list[CriticalParameter] = []
    quality: QualityReport | None = None
    log: list[LogEntry] = []
    extensions: dict[str, Any] = Field(
        {}, description="Данные внешних конвейеров: ключ — имя конвейера или команды. С версии 1.2"
    )


def report_json_schema() -> str:
    """The report JSON Schema exactly as committed in ``docs/report.schema.json``."""
    return json.dumps(Report.model_json_schema(), ensure_ascii=False, indent=2) + "\n"
