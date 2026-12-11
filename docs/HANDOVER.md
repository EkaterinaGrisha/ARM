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

Быстрый старт, Docker и переменные окружения — в [README.md](../README.md). Для разработки: `uv sync --all-packages --all-extras`, затем команды проверки из [CONTRIBUTING.md](../CONTRIBUTING.md#commands). Детектор и распознаватель PP-OCRv5 кладёт в `models/ppocr` скрипт `scripts/fetch_ppocr.sh`, словарь словоформ в `models/lexicon` — `scripts/fetch_lexicon.py`; без них сканы читает Tesseract или буквы шрифта ГОСТ не исправляются, и цифры замеров будут другими.

## Как повторить оценку

Конфигурация заморожена тегом `freeze-2026-12-05` ([EVALUATION.md](EVALUATION.md#заморозка)). Тег `freeze-2026-12-07` — тот же код с находками, которые называют сравниваемые стороны; значения и находки у него те же, и замеры ниже повторяются на любом из двух тегов. Числа единственного прогона test на теге `freeze-2026-11-24` лежат в `eval/results/freeze-2026-11-24`, замеры тега `freeze-2026-11-29`, переписанные новым тегом, — в `eval/results/freeze-2026-11-29`. На коде тега:

```bash
uv run python scripts/check_model_weights.py                  # файлы модели те же, что у замеров
uv run python eval/snapshots.py check demo synth arm          # отчёты те же, что у снимков
uv run python eval/snapshots.py check demo arm --vlm qwen3.6-35b-a3b-mlx
uv run python eval/synth_kits.py --heldout v3 --vlm qwen3.6-35b-a3b-mlx   # отложенная синтетика v3
uv run python eval/arm_gold.py arm-1 --vlm                    # dev
uv run python eval/arm_gold.py arm-2 --vlm                    # test; --second — вторая выборка
uv run python eval/arm_mutations.py arm-2 --seed 20261125 --copies 4   # файловые мутации; arm-3 — --copies 3
uv run python eval/reading_errors.py run --vlm --cache --stress
```

Комплекты заказчика лежат в `data/arm` и в репозиторий не входят; эталоны — `data/arm/gold/<комплект>.json` и `data/arm/gold/second/<комплект>.json` для второй выборки. Test меряется один раз на теге. Правки по test сделали `arm-2` и `arm-3` данными настройки, поэтому тег `freeze-2026-11-29` независимо мерили корпус v2 и вторая выборка. Правки по реальным комплектам выбраны по листам `arm-1`, `arm-2` и `arm-3`, вторая выборка — часть их документов, поэтому тег `freeze-2026-12-05` независимо меряет только корпус v3; изменение кода или настроек, которое меняет отчёт, — снова новый тег и повторный замер.

## Рецепты

Правило Блока 1. Код, тип и русское сообщение — в `kdcheck/checks/rules.py`, проверка — метод `_check_…` в `kdcheck/checks/completeness.py`, вызванный из `run`; пороги — в `configs/checks.yaml`. Тест на срабатывание и на близкий случай без срабатывания — в `packages/kdcheck/tests/test_completeness.py`. Строка в каталоге правил [report-format.md](report-format.md#правила-блока-1-discrepanciesrule_id) и мутация в `synth/src/synth/mutations.py`, чтобы полноту правила мерил `eval/synth_kits.py`.

Грамматика обозначений. Раздел `designations` в `configs/dictionaries.yaml` ([ADR-0016](adr/0016-designation-grammars.md)): шаблон, примеры и контрпримеры. Комплект читается грамматиками, которые видны в именах его файлов, и теми, что включены всегда. Примеры проверяет `packages/kdcheck/tests/test_designations.py`.

Форма основной надписи. Раздел `title_block.forms` в `configs/forms.yaml`: линии формы и ячейки в миллиметрах от угла рамки, как у форм 1, 2 и 2а ГОСТ 2.104. Поиск формы на растре — `kdcheck/layout/raster.py`, на векторе — по текстовому слою; тест — `test_raster.py` и `test_extract.py`.

Шаблон параметра. Формулировки ТТ — `patterns` в `configs/dictionaries.yaml` (ГОСТ 25670, ГОСТ 30893.1), разбор размеров, резьб, шероховатости и рамок допусков — `kdcheck/params/parameters.py`, таблицы допусков и квалитетов — `configs/tolerances.yaml`, критичность — `configs/criticality.yaml`. Тест — `test_params.py`.

Изменение контракта отчёта поднимает `schema_version` и требует `sh scripts/export_schema.sh` и обновления фикстур `samples/` и `frontend/public/demo/report.json`.

## Модель вне macOS

Числа с моделью получены на сборке `lmstudio-community/Qwen3.6-35B-A3B-MLX-4bit` в LM Studio на Apple M5 с 32 ГБ; модель занимает около 20,4 ГБ. Ядро обращается к любому OpenAI-совместимому серверу: адрес — `vlm.base_url` в `configs/models.yaml` или `ARM_VLM_URL`, включение — `kdcheck run --vlm` или `ARM_VLM=1`, в веб-интерфейсе — флажок при загрузке комплекта. На Linux с GPU это vLLM или llama.cpp; образ Docker содержит только ядро и API, сервер модели запускается рядом, и контейнеру передаётся его адрес. Другая сборка тех же весов, GGUF или другая квантизация, — другая конфигурация: `scripts/check_model_weights.py` сверяет файлы с хэшами `vlm.weights`, а качество и порог отметки «проверить» нужно измерить заново (`eval/arm_gold.py arm-1 --vlm`, `eval/reading_errors.py run --vlm`, `eval/review_calibration.py`). На Linux с GPU модель не мерилась.

## Чего нет

Входа по паролю в API нет, страницы для просмотра рисует процесс API, архивы zip не принимаются ([README.md](../README.md#ограничения)). Ограничения качества — [EVALUATION.md](EVALUATION.md#ограничения-известные-до-test), раздел test и [ограничения после правок](EVALUATION.md#ограничения-после-правок).

## Лицензия

Код — Apache-2.0, текст в [LICENSE](../LICENSE). Модели PP-OCRv5, Tesseract и Qwen3.6-35B-A3B, которые ядро скачивает или вызывает, тоже распространяются по Apache-2.0 и в репозиторий не входят. Словарь Hunspell `ru_RU` распространяется по BSD-подобной лицензии, тоже в репозиторий не входит; ядро хранит его развёрнутым, такая изменённая версия помечена в `models/lexicon/ru_RU.json`, текст лицензии лежит рядом. AGPL в поставке нет: зависимости `backend/requirements.txt` проверяет `scripts/check_licenses.sh` в CI.
