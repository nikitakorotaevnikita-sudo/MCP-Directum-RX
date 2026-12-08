# Правовые акты

## Типы

| Что | Тип | Вид |
|---|---|---|
| Проект правового акта и принятый правовой акт | `GD.LegalActs.LegalAct` (предок — `GD.LegalActs.LegalDocumentBase`, абстрактный) | документ |
| Категория (постановление, распоряжение, указ…) | `GD.LegalActs.LegalActCategory` | справочник |
| Согласование НПА | `GD.LegalActs.LegalActApprovalTask`; с доп. согласующими — `GD.LegalActs.LegalActAdditionalApprovalTask` | задача |
| Согласование по регламенту (общее) | `Sungero.Docflow.ApprovalTask` | задача |
| Задание согласующему | `Sungero.Docflow.ApprovalAssignment` | задание |

**Проект и принятый акт — один тип.** Различает их вид документа (`DocumentKind`): «Проект правового акта» и
«Правовой акт». У проекта после принятия заполнены `RegNumberLegalAct` («От 30.04.2026 № 011/26») и
`DateOfPublication`; у принятого акта `ProjectId` — ид его проекта.

## Свойства (`GD.LegalActs.LegalAct`)

| Свойство | Что это | Значения |
|---|---|---|
| `Name`, `Subject` | Имя, содержание (заголовок акта) | строки |
| `RegistrationNumber`, `RegistrationDate` | Рег. № и дата документа | «26-047»; дата |
| `DocumentKind` | Вид: проект или акт | ссылка (по имени — `DocumentKind.Name`) |
| `Category` | Категория | ссылка (`Category.Name contains Постановление`) |
| `IsNormative` | Нормативный | логическое |
| `InternalApprovalState` | Согласование | `OnApproval` — на согласовании, `OnRework` — на доработке, `PendingSign` — на подписании, `Signed` — подписан, `Aborted` — прекращено, `Sending` — рассылка, `Publication` — публикация |
| `LifeCycleState` | Состояние | `Draft` — в разработке, `Active` — действующий, `Obsolete` — утратил силу |
| `RegistrationState` | Регистрация | `Registered`, `Reserved`, `NotRegistered` |
| `ExecutionState`, `ControlExecutionState` | Исполнение, контроль | см. перечисления в карточке |
| `IsPublication`, `PlaceOfPublication`, `DateOfPublication` | Публикация | логическое; строка; дата |
| `RegNumberLegalAct` | Рег. № принятого НПА (у проекта) | строка |
| `ProjectId` | Ид проекта (у принятого акта) | число |
| `PreparedBy`, `Department`, `Assignee`, `OurSignatory`, `Author` | Подготовил, подразделение, исполнитель, подписал, автор | ссылки |
| `LeadingDocument` | Ведущий документ | ссылка |

Набор `properties` для списка: `Name`, `RegistrationNumber`, `RegistrationDate`, `DocumentKind`, `Category`,
`InternalApprovalState`.

## Проверенные фильтры

| Задача | filter |
|---|---|
| Только проекты | `[property: DocumentKind.Name, op: contains, value: Проект]` |
| Только принятые акты | `[property: DocumentKind.Name, op: eq, value: Правовой акт]` |
| На согласовании | `[property: InternalApprovalState, op: eq, value: OnApproval]` |
| На доработке / на подписании | `… value: OnRework` / `… value: PendingSign` |
| Нормативные опубликованные | `and: [[property: IsNormative, op: eq, value: true], [property: DateOfPublication, op: isNull, value: false]]` |
| По категории | `[property: Category.Name, op: contains, value: Распоряжение]` |
| За период | `and: [[property: RegistrationDate, op: ge, value: …], [property: RegistrationDate, op: le, value: …]]` |
| По теме | `[property: Subject, op: contains, value: …]` (или `Name`) |
| Принятый акт по проекту | `[property: ProjectId, op: eq, value: <ид проекта>]` |
| По подразделению-разработчику | `[property: Department.Name, op: contains, value: …]` |

## Где застряло согласование

1. Задачи по проекту: `find_tasks_by_attachment` — тип `GD.LegalActs.LegalAct`, ид проекта. Задача согласования —
   тип `LegalActApprovalTask` или `ApprovalTask`; срок задачи — `MaxDeadline`, статус — `Status`.
2. Текущие задания: `find_entities` по **общему типу** `Sungero.Workflow.Assignment` (задания согласования НПА имеют
   тип `Sungero.DocflowApproval.EntityApprovalAssignment`, а не ApprovalAssignment),
   `and: [[property: MainTask, op: eq, value: <ид задачи>], [property: Status, op: eq, value: InProcess]]`,
   properties: `Subject`, `Performer`, `Deadline`, `Created`. `MainTask` ловит и задания подзадач (дополнительные
   согласующие); `Task` — только прямые. У кого задание — тот сейчас согласует; `Deadline` в прошлом — просрочено.
3. Результаты прошлых этапов: тот же запрос со `Status eq Completed`, properties `Performer`, `Result`, `Completed`.
4. Замечания согласующих — переписка задачи: `find_child_entities`, коллекция `Texts` задачи (см. `tasks.md`).
   Пустой `Body` — комментария нет.

Все задания согласования в работе по НПА (без конкретного проекта): `find_entities` по `Sungero.Workflow.Assignment`,
`and: [[property: Status, op: eq, value: InProcess], [property: Subject, op: contains, value: правового акта]]`.

## Текст проекта

`references/documents.md`, «Текст документа». Сравнение редакций — скачать тела двух версий и сравнить кодом.
