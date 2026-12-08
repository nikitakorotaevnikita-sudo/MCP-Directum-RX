# Поручения, задания, задачи

## Типы

| Что | Тип |
|---|---|
| Любая задача (предок) | `Sungero.Workflow.Task` |
| Любое задание (предок) | `Sungero.Workflow.Assignment` |
| Поручение (задача на исполнение) | `Sungero.RecordManagement.ActionItemExecutionTask` |
| Задание исполнителю поручения | `Sungero.RecordManagement.ActionItemExecutionAssignment` |
| Рассмотрение документа | `Sungero.RecordManagement.DocumentReviewTask` / задание `DocumentReviewAssignment` |
| Согласование | `Sungero.Docflow.ApprovalTask` / задание `Sungero.Docflow.ApprovalAssignment` |
| Запрос отчёта по поручению | `Sungero.RecordManagement.StatusReportRequestTask` |

**Срок задачи — `MaxDeadline`**, у задания и поручения — `Deadline`. Номера у задач и заданий нет: называй их темой
(`Subject`), датой и автором.

## Поручение (`ActionItemExecutionTask`)

| Свойство | Что это | Значения |
|---|---|---|
| `Subject`, `ActionItem` | Тема, текст поручения | строки |
| `Assignee`, `AssignedBy`, `Supervisor`, `Author` | Исполнитель, выдал, контролёр, автор | ссылки |
| `Deadline`, `ActualDate`, `Created`, `Started` | Срок, факт. дата исполнения, создано, отправлено | даты |
| `Status` | Статус задачи | `Draft`, `InProcess`, `Suspended`, `Completed`, `Aborted`, `UnderReview` |
| `ExecutionState` | Состояние исполнения | `OnExecution`, `OnControl`, `OnRework`, `Executed`, `Aborted` |
| `IsUnderControl` | На контроле | логическое |
| `ActionItemType` | Тип | `Main`, `Additional`, `Component` |
| `Report`, `ReportNote` | Отчёт исполнителя | текст |
| `ParentTask`, `MainTask` | Ведущая, главная задача | ссылки |

## Задание (`Sungero.Workflow.Assignment`)

`Subject`, `Performer` (кому), `Author` (от кого), `Status` (InProcess, Suspended, Completed, Aborted), `Deadline`,
`Created`, `Completed`, `CompletedBy`, `Result`, `Task` (задача), `IsRead`, `Importance` (High, Normal, Low).

## Проверенные фильтры

| Задача | Тип | filter |
|---|---|---|
| Поручения просрочены | ActionItemExecutionTask | `and: [[property: Status, op: eq, value: InProcess], [property: Deadline, op: lt, value: <сегодня>]]` |
| Поручения исполнителя | ActionItemExecutionTask | `[property: Assignee.Name, op: contains, value: …]` или по ид |
| Поручения на контроле | ActionItemExecutionTask | `[property: IsUnderControl, op: eq, value: true]` |
| Выданные сотрудником | ActionItemExecutionTask | `[property: AssignedBy.Name, op: contains, value: …]` |
| Задания сотрудника в работе | Assignment | `and: [[property: Performer.Name, op: contains, value: …], [property: Status, op: eq, value: InProcess]]` |
| Задания со сроком сегодня | Assignment | `and: [[property: Status, op: eq, value: InProcess], [property: Deadline, op: eq, value: <сегодня>]]` |
| Задания по задаче (включая подзадачи) | Assignment | `[property: MainTask, op: eq, value: <ид задачи>]` (только прямые — `Task`) |

Конкретные типы заданий бывают неожиданными (согласование НПА — `Sungero.DocflowApproval.EntityApprovalAssignment`),
поэтому задания по задаче ищи через общий тип `Sungero.Workflow.Assignment`.

## Задачи по документу и переписка

- Задачи, где документ во вложениях: `find_tasks_by_attachment` (тип документа, ид, `limit`). **properties у этого
  инструмента нет** — каждая задача приходит со всеми ~25 свойствами (≈850 токенов), поэтому `limit` 3–5.
- Переписка и отчёты: `find_child_entities`, коллекция `Texts` задачи или задания, properties `Author`, `Created`,
  `Body`, `limit` 5–10. Тексты длинные — бери последние, `orderBy` property `Created`, direction `desc`.
- Вложения задачи — коллекция `AttachmentDetails` (AttachmentId, AttachmentTypeGuid, GroupId).
