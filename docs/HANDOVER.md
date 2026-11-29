# Передача

Что где лежит, как запустить и повторить оценку, как добавить правило, грамматику обозначений, форму основной надписи и шаблон параметра. Требования кейса — [CASE.md](CASE.md), устройство — [ARCHITECTURE.md](ARCHITECTURE.md), модули и движки подробно — [TECHNICAL.md](TECHNICAL.md), решения — [adr/](adr/), качество — [EVALUATION.md](EVALUATION.md).

## Карта кода

| Где | Что |
| --- | --- |
| `packages/kdcheck` | ядро и CLI `kdcheck run`: вся логика Блоков 1 и 2 |
| `kdcheck/ingest`, `kdcheck/layout`, `kdcheck/ocr`, `kdcheck/render.py` | чтение файлов комплекта, геометрия листа и основной надписи, OCR и картинки страниц |
| `kdcheck/extract` | основная надпись, строки спецификации, технические требования, отметка «проверить» |
| `kdcheck/vlm` | клиент сервера модели и промпты ячеек, строк, ТТ и поля чертежа |
| `kdcheck/normalize`, `kdcheck/params` | обозначения, наименования, литеры; параметры, допуски, квалитеты, критичность |
| `kdcheck/tree`, `kdcheck/checks` | документы из нескольких файлов, дерево изделия, правила Блока 1 |
| `kdcheck/schemas`, `kdcheck/report` | контракт отчёта (pydantic) и выгрузки JSON, CSV, XLSX, HTML |
| `backend/arm_web` | API на FastAPI: задания, загрузка, страницы для просмотра; само ядро вызывает отдельным процессом |
| `frontend` | веб-интерфейс на React; типы отчёта генерируются из `docs/report.schema.json` |
| `configs`, `prompts` | пороги, формы ГОСТ, словари, модели; версии промптов |
| `synth` | генератор синтетических комплектов с заложенными ошибками и разметкой |
| `eval` | замеры и эталон; результаты — `eval/results`, данные заказчика — `data/`, вне git |

## Запуск

Быстрый старт, Docker и переменные окружения — в [README.md](../README.md). Для разработки: `uv sync --all-packages --all-extras`, затем команды проверки из [CONTRIBUTING.md](../CONTRIBUTING.md#commands). Распознаватель ячеек PP-OCRv5 кладёт в `models/ppocr` скрипт `scripts/fetch_ppocr.sh`; без него ячейки читает Tesseract, и цифры замеров будут другими.

## Как повторить оценку

Конфигурация заморожена тегом `freeze-2026-11-24` ([EVALUATION.md](EVALUATION.md#заморозка)). На этом коде:

```bash
uv run python eval/snapshots.py check                     # отчёты те же, что у снимков
uv run python eval/synth_kits.py --heldout --vlm qwen3.6-35b-a3b-mlx   # отложенная синтетика
uv run python eval/arm_gold.py arm-1 --vlm                 # dev; arm-2, arm-3 — test
uv run python eval/arm_mutations.py arm-2                   # файловые мутации test
uv run python eval/reading_errors.py run --vlm --cache --stress
```

Комплекты заказчика лежат в `data/arm` и в репозиторий не входят; эталоны — `data/arm/gold/<комплект>.json`. Test меряется один раз: изменение кода или настроек, которое меняет отчёт, — новый тег, и цифры test после него уже не независимы.

## Рецепты

Правило Блока 1. Код, тип и русское сообщение — в `kdcheck/checks/rules.py`, проверка — метод `_check_…` в `kdcheck/checks/completeness.py`, вызванный из `run`; пороги — в `configs/checks.yaml`. Тест на срабатывание и на близкий случай без срабатывания — в `packages/kdcheck/tests/test_completeness.py`. Строка в каталоге правил [report-format.md](report-format.md#правила-блока-1-discrepanciesrule_id) и мутация в `synth/src/synth/mutations.py`, чтобы полноту правила мерил `eval/synth_kits.py`.

Грамматика обозначений. Раздел `designations` в `configs/dictionaries.yaml` ([ADR-0016](adr/0016-designation-grammars.md)): шаблон, примеры и контрпримеры. Комплект читается грамматиками, которые видны в именах его файлов, и теми, что включены всегда. Примеры проверяет `packages/kdcheck/tests/test_designations.py`.

Форма основной надписи. Раздел `title_block.forms` в `configs/forms.yaml`: линии формы и ячейки в миллиметрах от угла рамки, как у форм 1, 2 и 2а ГОСТ 2.104. Поиск формы на растре — `kdcheck/layout/raster.py`, на векторе — по текстовому слою; тест — `test_raster.py` и `test_extract.py`.

Шаблон параметра. Формулировки ТТ — `patterns` в `configs/dictionaries.yaml` (ГОСТ 25670, ГОСТ 30893.1), разбор размеров, резьб, шероховатости и рамок допусков — `kdcheck/params/parameters.py`, таблицы допусков и квалитетов — `configs/tolerances.yaml`, критичность — `configs/criticality.yaml`. Тест — `test_params.py`.

Изменение контракта отчёта поднимает `schema_version` и требует `sh scripts/export_schema.sh` и обновления фикстур `samples/` и `frontend/public/demo/report.json`.

## Модель вне macOS

Числа с моделью получены на сборке `lmstudio-community/Qwen3.6-35B-A3B-MLX-4bit` в LM Studio на Apple M5 с 32 ГБ; модель занимает около 20,4 ГБ. Ядро обращается к любому OpenAI-совместимому серверу: адрес — `vlm.base_url` в `configs/models.yaml` или `ARM_VLM_URL`, включение — `ARM_VLM=1`. На Linux с GPU это vLLM или llama.cpp; образ Docker содержит только ядро и API, сервер модели запускается рядом, и контейнеру передаётся его адрес. Другая сборка тех же весов, GGUF или другая квантизация, — другая конфигурация: `scripts/check_model_weights.py` сверяет файлы с хэшами `vlm.weights`, а качество и порог отметки «проверить» нужно измерить заново (`eval/arm_gold.py arm-1 --vlm`, `eval/reading_errors.py run --vlm`, `eval/review_calibration.py`). На Linux с GPU модель не мерилась.

## Чего нет

Входа по паролю в API нет, страницы для просмотра рисует процесс API, архивы zip не принимаются ([README.md](../README.md#ограничения)). Ограничения качества — [EVALUATION.md](EVALUATION.md#ограничения-известные-до-test) и раздел test там же.
