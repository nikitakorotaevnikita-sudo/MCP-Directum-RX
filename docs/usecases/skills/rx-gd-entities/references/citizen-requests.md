# Обращения граждан

## Типы

| Что | Тип | Вид |
|---|---|---|
| Обращение гражданина | `GD.CitizenRequests.Request` | документ |
| Ответ заявителю, сопроводительное письмо, уведомление о переадресации | `GD.CitizenRequests.OutgoingRequestLetter` | документ |
| Вопрос классификатора | `GD.CitizenRequests.Question` | справочник |
| Подвопрос | `GD.CitizenRequests.SubQuestion` | справочник |
| Раздел / Тематика / Тема классификатора | `GD.CitizenRequests.Section` / `.Topic` / `.Theme` | справочник |
| Муниципальный район | `GD.GovernmentCommons.MunicipalArea` | справочник |
| Заявитель (персона) | `Sungero.Parties.Person` | справочник |
| Задача на направление по компетенции | `GD.CitizenRequests.RequestTransferTask` | задача |
| Регистрация из ПОС / интернет-приёмной | `GD.CitizenRequests.RegisterPosRequestTask`, `RegisterWebReceptionRequestTask` | задача |

## Обращение (`GD.CitizenRequests.Request`) — нужные свойства

| Свойство | Что это | Значения / формат |
|---|---|---|
| `Name` | Имя документа (для ссылки в ответе) | строка |
| `RegistrationNumber`, `RegistrationDate` | Рег. № и дата регистрации | «47-ОГ»; дата. У незарегистрированных номер пуст |
| `RequestDate` | Дата поступления | дата-время |
| `Deadline` | Срок исполнения (текущий) | дата |
| `InitialDeadline` | Первоначальный срок | дата |
| `LifeCycleState` | Состояние рассмотрения | `Draft` — не зарегистрировано; `Active` — на рассмотрении; `InWorkExtended` — рассмотрение продлено; `Transferred` — направлено по компетенции; `Explained` — разъяснено; `ActionsTaken` — меры приняты; `Supported` / `NotSupported` — поддержано / не поддержано; `Answered` — дан ответ автору; `Denied` — отказано; `Obsolete` — оставлено без ответа; `Outdated` — недействующий |
| `Assignee` | Исполнитель | ссылка → сотрудник |
| `ActualAssigneesStringGD` | Актуальные исполнители (строкой) | строка |
| `FullName` | ФИО заявителя | строка |
| `Correspondent` | Заявитель | ссылка → `Sungero.Parties.Person` |
| `PostalAddress`, `Email`, `Phones` | Контакты заявителя | строки — **персональные данные**, показывать только по прямой просьбе |
| `Question`, `SubQuestion` | Основной вопрос и подвопрос | ссылки |
| `QuestionsNames`, `QuestionsThemes`, `QuestionsTopics`, `QuestionsSections` | **Все** вопросы, темы, тематики, разделы строкой, с кодами | «1154. Перебои в водоснабжении / 0742. …»; тема «0139. Образование…», тематика «0013. …», раздел «0002. Социальная сфера» |
| `IsManyQuestion` | Несколько вопросов | логическое |
| `MunicipalArea`, `City`, `Settlement`, `Region` | Территория | ссылки |
| `ProblemAddress` | Адрес проблемы | строка |
| `RequestType` | Тип | `Individual`, `Anonymous`, `Collective` |
| `ReceiptForm` | Форма поступления | `Oral`, `Written`, `Electronic` |
| `IsRepeated`, `ReceiptMultiplicity` | Повторное; кратность | логическое; `Primary`, `Secondary`, `Repeated` |
| `ReceivedFrom` | Направлено из (организация) | ссылка |
| `TransferredTo` | Направлено в (по компетенции) | ссылка |
| `AnswerLetter` | Ответ заявителю | ссылка → исходящее письмо |
| `ExternalId`, `PosStatus` | ИД и статус в ПОС | строка; `PartSent`, `Sent`, `PartAccepted`, `Accepted` |
| `IsUrgencyGD` | Срочность | логическое |
| `DocumentKind`, `Department`, `BusinessUnit`, `PreparedBy` | Вид, подразделение, наша организация, подготовил | ссылки |
| `ResponseDate` | Дата ответа | дата |
| `ExecutionState` | Исполнение | `OnReview`, `Sending`, `WithoutExecut`, `OnExecution`, `Executed`, `Aborted` |
| `AuthorityMatter`, `IsOral`, `NumberOfCitizens`, `Addressee` | Предмет ведения, устное, кол-во граждан, адресат | ссылка; логическое; число; ссылка |

Форматы: дата без времени приходит как «2026-11-25», дата со временем — «2026-11-20T00:00:00+03:00» (со смещением,
без Z). `displayValue` ссылки на вопрос содержит код: «1154. Перебои в водоснабжении».

Коллекции (только `find_child_entities`, фильтровать по ним в `find_entities` нельзя): `Questions` (Question,
SubQuestion, Number, ReviewResult, Transfer, TransferredTo), `ProlongationDeadline` (NewDeadline,
ReasonChangeDeadline), `SendedNotices` (Date, Type), `Addressees`, `SocialPositions`, `BenefitCategories`.

Стандартный набор `properties` для списка: `Name`, `RegistrationNumber`, `RequestDate`, `Deadline`,
`LifeCycleState`, `Assignee`. Для одной карточки добавь `FullName`, `QuestionsNames`, `MunicipalArea`,
`ReceiptForm`, `IsRepeated`, `AnswerLetter`.

## Проверенные фильтры

| Задача | filter |
|---|---|
| В работе (не закрыто) | `[property: LifeCycleState, op: in, value: [Active, InWorkExtended]]` |
| Срок нарушен | `and: [[property: Deadline, op: lt, value: <сегодня>], <в работе>]` |
| Срок истекает в ближайшие N дней | `and: [[property: Deadline, op: ge, value: <сегодня>], [property: Deadline, op: le, value: <сегодня+N>], <в работе>]` |
| Поступили за период | `and: [[property: RequestDate, op: ge, value: <начало>], [property: RequestDate, op: le, value: <конец>]]` |
| По рег. номеру | `[property: RegistrationNumber, op: eq, value: 47-ОГ]` (часть номера — `contains`) |
| По вопросу или теме (любому из вопросов обращения) | `[property: QuestionsNames, op: contains, value: водоснаб]`; тема — `QuestionsThemes`, раздел — `QuestionsSections` |
| По коду вопроса | `[property: QuestionsNames, op: contains, value: 1154.]` |
| По основному вопросу (ид известен) | `[property: Question, op: eq, value: 2023]` |
| По району | `[property: MunicipalArea.Name, op: contains, value: Муромский]` |
| По населённому пункту | `[property: City.Name, op: contains, value: …]` |
| По заявителю | `[property: FullName, op: contains, value: Петров]` |
| По исполнителю | `[property: Assignee.Name, op: contains, value: Концева]` (для однозначности — по ид сотрудника) |
| Повторные | `[property: IsRepeated, op: eq, value: true]` |
| Все обращения заявителя (история) | `[property: Correspondent, op: eq, value: <ид персоны из карточки>]`; без персоны — `FullName contains <фамилия>` (возможны однофамильцы) |
| Продлённые | `[property: LifeCycleState, op: eq, value: InWorkExtended]`; продление видно по `Deadline` позже `InitialDeadline` (коллекция `ProlongationDeadline` бывает пустой) |
| Коллективные | `[property: RequestType, op: eq, value: Collective]` |
| Несколько обращений по ид одним вызовом | `[property: Id, op: in, value: [<ид>, <ид>]]` |
| По региону | `[property: Region.Name, op: contains, value: …]` |
| Не зарегистрированные | `[property: LifeCycleState, op: eq, value: Draft]` |
| Направленные по компетенции | `[property: LifeCycleState, op: eq, value: Transferred]` |
| Без ответа (закрыты, ответа нет) | `and: [[property: LifeCycleState, op: in, value: [Explained, ActionsTaken, Supported, NotSupported, Answered, Denied]], [property: AnswerLetter, op: isNull, value: true]]` |

Сортировка по сроку: `orderBy` — property `Deadline`, direction `asc`.

## Ответ заявителю (`GD.CitizenRequests.OutgoingRequestLetter`)

Вид документа обычно «Ответное письмо» (`DocumentKind.Name`). Обязательные при создании: Name, BusinessUnit,
PreparedBy, Department, DocumentKind (Created ставит RX) — перед `create_entity` всё равно `describe_entity_type`.

Свойства: `Name`, `RegistrationNumber`, `RegistrationDate`, `Request` (обращение), `Result` (Transferred, Explained,
ActionsTaken, Supported, NotSupported, Denied, Active, Answered), `Subject`, `OurSignatory` (подписал), `PreparedBy`,
`Assignee`, `InternalApprovalState` (OnApproval, OnRework, PendingSign, Signed, Aborted), `SentDate`, `NewDeadline`
и `Underpinning` (продление срока и обоснование). Если письмо на несколько обращений — они в коллекции `Requests`
(Request, Result, Question, TransferredTo).

| Задача | Как |
|---|---|
| Ответы по обращению | `find_entities` по OutgoingRequestLetter, `[property: Request, op: eq, value: <ид обращения>]` |
| Ответы по нескольким обращениям сразу | `[property: Request, op: in, value: [<ид>, <ид>, …]]` |
| **Практика: ответы на тот же вопрос — одним запросом** | `[property: Request.QuestionsNames, op: contains, value: 0328.]` — код вопроса **с точкой**, иначе «115» найдёт и «1154»; тема — `Request.QuestionsThemes` |
| Ответы за период | `and: [[property: Request, op: isNull, value: false], [property: RegistrationDate, op: ge, value: …], [property: RegistrationDate, op: le, value: …]]` |
| Текст ответа | `references/documents.md`, «Текст документа» |
| Ответ одного обращения из карточки | свойство `AnswerLetter` у обращения |

## Классификатор

Вопрос (`Question`): `Name`, `FullCode` (полный код «0005.0005.0056.1154»), `Code`, `Section`, `Topic`, `Theme`,
`Status` (Active, Closed). Подвопрос (`SubQuestion`): те же + `Question`. Раздел, тематика, тема: `Name`, `Code`,
`Status`.

- Найти вопрос по слову: `[property: Name, op: contains, value: теплоснаб]` и `[property: Status, op: eq, value: Active]`.
- По коду: `[property: FullCode, op: startsWith, value: 0005.0005.0056]` — все вопросы темы 0056.

## Задачи по обращению

`find_tasks_by_attachment` с типом `GD.CitizenRequests.Request` и ид обращения — рассмотрение, поручения, направление
по компетенции. Дальше — `references/tasks.md`.
