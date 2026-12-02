"""Каталог наборов открытых данных портала budget.gov.ru (ГИИС «Электронный бюджет»), проверенных вручную 02.12.2026.

Каждый набор: код для тулов (alias), идентификатор на портале, назначение, фильтр по региону и поля для аналитики.
Регион: у бюджетных наборов — префикс кода бюджета (код на основе ОКТМО, 8 цифр; Удмуртия — «94»), у реестра
участников — код субъекта (Удмуртия — «18»). Портал ищет значение фильтра как ПОДСТРОКУ, поэтому префикс
дополняется «_» до 8 символов («94______»); это делает клиент.
"""

from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class Dataset:
    alias: str
    id: str
    title: str
    group: str
    region_filter: str | None = None  # поле фильтра; значение — префикс с «%» (budget) или точный код (regioncode)
    region_kind: str | None = None  # "oktmo" — префикс ОКТМО бюджета; "subject" — код субъекта РФ
    sum_fields: tuple[str, ...] = ()
    group_fields: tuple[str, ...] = ()
    filters: tuple[str, ...] = ()  # проверенные поля фильтров
    note: str = ""
    keywords: tuple[str, ...] = field(default=())
    unit_field: str | None = None  # поле метки единиц (РУБ / ТЫС РУБ) — показывается, суммы не пересчитываются
    version_fields: tuple[str, ...] = ()  # бюджетный цикл или редакция закона: без отбора суммы задваиваются


BUDGET_SUMS = ("sumnextyear", "sumfirstyearplper", "sumsecondyearplper")
CYCLE = ("informationset.budgetcycle",)
LAW_VERSION = ("pzsubbudgetlaw.datelawproject", "pzsubbudgetlaw.budlawnumber")
LAW_UNIT = "pzsubbudgetlaw.okeiname"
LAW_NOTE = ("В наборе все редакции закона (закон, изменения, проекты) — отбирайте одну: filters "
            "{\"pzsubbudgetlaw.budlawnumber\": \"66-РЗ\"} (подстрока) или group_by по редакции; список редакций — "
            "eb_aggregate с group_by [\"pzsubbudgetlaw.datelawproject\", \"pzsubbudgetlaw.budlawnumber\"]. Метка единиц "
            "(okeiname) ненадёжна: «ТЫС РУБ» встречается при суммах в рублях — сверяйте порядок величин")

DATASETS: tuple[Dataset, ...] = (
    # --- организации и бюджеты ---
    Dataset("participants", "ubpandnubp", "Реестр участников бюджетного процесса и юрлиц, не являющихся участниками",
            "Организации", "regioncode", "subject", (), ("info.orgTypeName", "info.okopfName", "info.oktmoName"),
            ("inn", "ogrn", "regioncode"),
            "ОИВ, ОМСУ, учреждения: ИНН, ОГРН, ОКТМО, учредитель, тип учреждения. Фильтры: inn, ogrn, regioncode "
            "(код субъекта, Удмуртия — 18). Поиска по названию API не поддерживает",
            ("организация", "учреждение", "инн", "огрн", "участник")),
    Dataset("budget_exec", "7710568760-BUDGETEXEC", "Отчёты об исполнении бюджета (федеральный и консолидированные)",
            "Исполнение бюджета", None, None, (), ("budget.budgetname",), ("budget.budgetcode",),
            "61 запись: только бюджеты верхнего уровня; отчёты — вложенные документы",
            ("исполнение", "отчет", "бюджет")),
    # --- субсидии, соглашения, трансферты ---
    Dataset("agreements", "7710568760-REGISTAGREEMENT", "Реестр соглашений о субсидиях, бюджетных инвестициях и МБТ",
            "Субсидии и трансферты", None, None, ("info.sumsubrub",), ("grbs.shortname", "info.mfname"),
            ("info.regnum",),
            "1,9 млн соглашений; фильтра по региону нет — ищите по номеру соглашения (info.regnum) или по ГРБС",
            ("соглашение", "субсидия", "грант", "трансферт")),
    Dataset("mbt_plan", "7710568760-PLANMBTFB", "Перечень и объём межбюджетных трансфертов из федерального бюджета",
            "Субсидии и трансферты", "budget.budgetcode", "oktmo", ("sumyear",), ("budget.budgetname", "kvsr.name"),
            ("budget.budgetcode", "kvsr.name"), "2,1 млн строк; по Удмуртии — около 31 тыс.",
            ("трансферт", "мбт", "межбюджетн", "субвенц", "дотац"), version_fields=CYCLE),
    Dataset("subsidies_fb", "7710168360-SUBSULFLIPFB", "Субсидии из федерального бюджета юрлицам, ИП и физлицам-производителям",
            "Субсидии и трансферты", None, None, BUDGET_SUMS, ("grbscode", "subsidies"), ("grbscode",),
            "Около 5,5 тыс. записей; фильтр по коду ГРБС (grbscode)",
            ("субсидия", "юрлиц", "грант", "федеральн")),
    Dataset("subsidies_mo", "7710168360-SUBSULFLIPBSMO", "Субсидии из бюджетов субъектов и МО юрлицам, ИП и физлицам",
            "Субсидии и трансферты", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("budget.budgetname", "kvsr.name", "subsidies"),
            ("budget.budgetcode", "informationset.budgetcycle", "kvsr.name"),
            "106 тыс. записей; по Удмуртии — 382. Записи всех бюджетных циклов (2022–2026) — для суммы за год "
            "фильтруйте informationset.budgetcycle", ("субсидия", "юрлиц", "муниципальн", "регион"),
            version_fields=CYCLE),
    # --- нацпроекты ---
    Dataset("np_passports", "7710168360-NPPASSPORT", "Паспорта национальных проектов: цели, задачи, финансирование, участники",
            "Национальные проекты", None, None, (), ("name",), ("codeproject",),
            "34 нацпроекта, в т.ч. D «Цифровая экономика» (2018–2024) и Ц «Экономика данных и цифровая трансформация "
            "государства» (2025–2030). Портал отдаёт по 10 на страницу. Поля-списки: nationalgoals (нац. цели), tasks "
            "(задачи), purposes (показатели с базовыми и плановыми значениями), finsupports (финансирование по годам "
            "fo2019…fo2030, тыс. руб.), nationalprojectstructure (федеральные проекты) — запрашивайте их в fields",
            ("нацпроект", "национальн", "проект", "цифровая экономика")),
    # --- муниципальный уровень ---
    Dataset("mo_finplan_ba", "7710168360-MEDIUMFINPLANMOBA", "Среднесрочный финплан МО: бюджетные ассигнования",
            "Муниципальные бюджеты", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("budget.budgetname", "kvsr.name", "rzpr.name"),
            ("budget.budgetcode",), "190 тыс. строк; по Удмуртии — 138", ("финплан", "ассигнован", "расход", "муниципальн")),
    Dataset("mo_finplan_main", "7710168360-MEDIUMFINPLANMOMAINCHARMB", "Среднесрочный финплан МО: основные характеристики местного бюджета",
            "Муниципальные бюджеты", "budget.budgetcode", "oktmo",
            ("sumrepyear", "sumcuryear") + BUDGET_SUMS, ("budget.budgetname", "mrksfpmo"), ("budget.budgetcode",),
            "Доходы, расходы, дефицит, долг местных бюджетов", ("доход", "расход", "дефицит", "характеристик", "муниципальн")),
    Dataset("mo_finplan_revenue", "7710168360-MEDIUMFINPLANPROJECTEDREVENUE", "Среднесрочный финплан МО: прогноз доходов",
            "Муниципальные бюджеты", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("budget.budgetname", "subtypinc.incname"),
            ("budget.budgetcode",), "", ("доход", "прогноз", "муниципальн")),
    Dataset("mo_finplan_rzpr", "7710168360-MEDIUMFINPLANRZPR", "Среднесрочный финплан МО: расходы по разделам и подразделам",
            "Муниципальные бюджеты", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("budget.budgetname", "rzpr.name"),
            ("budget.budgetcode",), "", ("расход", "раздел", "муниципальн")),
    Dataset("mo_finplan_subsid", "7710168360-MEDIUMFINPLANDISTRSUBSID", "Среднесрочный финплан МО: распределение дотаций",
            "Муниципальные бюджеты", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("budget.budgetname",), ("budget.budgetcode",),
            "", ("дотаци", "муниципальн")),
    Dataset("mo_finplan_borrow", "7710168360-MEDIUMFINPLANPROGINTERBOR", "Среднесрочный финплан МО: программа внутренних заимствований",
            "Муниципальные бюджеты", "budget.budgetcode", "oktmo", (), ("budget.budgetname",), ("budget.budgetcode",),
            "", ("заимствован", "долг", "муниципальн")),
    Dataset("mo_budget_law_ba", "7710568760-PRBUDLAWMOBA", "Решение о бюджете МО: бюджетные ассигнования",
            "Муниципальные бюджеты", None, None, (), ("lawbudget.mpanameorganmo",), (),
            "Фильтра по региону нет (поле бюджета не фильтруется); число записей API не сообщает",
            ("решение о бюджете", "ассигнован", "муниципальн")),
    Dataset("mo_budget_law_debt", "7710568760-PRBUDLAWMOMUNICIPALDEBT", "Решение о бюджете МО: муниципальный долг",
            "Муниципальные бюджеты", None, None, (), (), (), "Фильтра по региону нет", ("долг", "муниципальн")),
    Dataset("mo_budget_law_guarantees", "7710568760-PRBUDLAWMOPROGGUARANTRUB", "Решение о бюджете МО: программа муниципальных гарантий",
            "Муниципальные бюджеты", None, None, (), (), (), "Фильтра по региону нет", ("гарант", "муниципальн")),
    # --- бюджет субъекта (закон о бюджете) ---
    Dataset("region_law_vsr", "7710568760-PRBUDLAWSUBMOVSR", "Закон о бюджете субъекта: ведомственная структура расходов",
            "Бюджет субъекта", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("kvsr.name", "rzpr.name", "kcsr.name", "kvr.name"),
            ("budget.budgetcode", "kvsr.name", "kcsr.code", "pzsubbudgetlaw.budlawnumber"),
            "Расходы по ведомствам (ГРБС), разделам, целевым статьям и видам расходов на 3 года — например, ассигнования "
            "Минцифры УР: region 94, filters {\"kvsr.name\": \"ЦИФРОВ\"}. " + LAW_NOTE,
            ("закон о бюджете", "ведомствен", "ассигнован", "грбс", "министерств", "расход"),
            unit_field=LAW_UNIT, version_fields=LAW_VERSION),
    Dataset("region_law_alloc", "7710568760-PRBUDLAWSUBMOALLOCAT", "Закон о бюджете субъекта: бюджетные ассигнования по разделам и целевым статьям",
            "Бюджет субъекта", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("rzpr.name", "kcsr.name", "kvr.name"),
            ("budget.budgetcode", "kcsr.code", "pzsubbudgetlaw.budlawnumber"), LAW_NOTE,
            ("закон о бюджете", "ассигнован", "госпрограмм", "целев"), unit_field=LAW_UNIT, version_fields=LAW_VERSION),
    Dataset("region_law_main", "7710568760-PRBUDLAWSUBMOMAINCHARACT", "Закон о бюджете субъекта: основные характеристики (доходы, расходы, дефицит)",
            "Бюджет субъекта", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("mark",), ("budget.budgetcode",), LAW_NOTE,
            ("закон о бюджете", "доход", "расход", "дефицит", "характеристик"), unit_field=LAW_UNIT, version_fields=LAW_VERSION),
    Dataset("region_law_income", "7710568760-PRBUDLAWSUBMOBUDINC", "Закон о бюджете субъекта: доходы",
            "Бюджет субъекта", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("mark",), ("budget.budgetcode",), LAW_NOTE,
            ("закон о бюджете", "доход"), unit_field=LAW_UNIT, version_fields=LAW_VERSION),
    Dataset("region_law_mbt", "7710568760-PRBUDLAWSUBMOMBT", "Закон о бюджете субъекта: межбюджетные трансферты",
            "Бюджет субъекта", "budget.budgetcode", "oktmo", BUDGET_SUMS, ("kvsr.name", "kcsr.name", "mark"),
            ("budget.budgetcode", "kvsr.name"), LAW_NOTE, ("закон о бюджете", "трансферт", "мбт", "муниципальн"),
            unit_field=LAW_UNIT, version_fields=LAW_VERSION),
    # --- услуги и работы ---
    Dataset("services_basic", "7710568760-BASICLISTSERVICE", "Базовые (отраслевые) перечни гос. и муниципальных услуг и работ",
            "Услуги и госзадания", None, None, (), ("info.foiv", "info.activityName"), ("srvcode",), "1 млн строк",
            ("услуг", "работ", "перечень", "госзадан")),
    Dataset("services_dep", "7710568760-DEPLISTSERVICE", "Ведомственные перечни гос. и муниципальных услуг и работ",
            "Услуги и госзадания", None, None, (), ("info.foiv", "info.activityName"), ("srvcode",), "425 тыс. строк",
            ("услуг", "работ", "ведомствен", "госзадан")),
    Dataset("services_region", "7710568760-REGIONLISTS", "Региональные перечни (классификаторы) гос. и муниципальных услуг и работ",
            "Услуги и госзадания", None, None, (), ("servicename",), ("regnumber",), "120 тыс. строк",
            ("услуг", "региональн", "перечень")),
    # --- справочники ---
    Dataset("oktmo", "7710568760-OKTMO", "ОКТМО — классификатор территорий муниципальных образований", "Справочники",
            "regioncode", "oktmo2", (), ("regioncode",), ("code", "regioncode"),
            "Фильтры: code (подстрока; «94______» — коды, начинающиеся с 94), regioncode (2 цифры ОКТМО, Удмуртия — 94)", ("октмо", "территори", "муниципальн")),
    Dataset("okved", "7710568760-OKVED", "ОКВЭД — виды экономической деятельности", "Справочники", None, None, (), (), ("code",),
            "", ("оквэд", "деятельност")),
    Dataset("okogu", "7710568760-OKOGU", "ОКОГУ — органы государственной власти и управления", "Справочники", None, None, (), (),
            ("code",), "", ("окогу", "орган")),
    Dataset("kbk_glava", "7710568760-KBKGLAVA", "КБК: коды главы (ведомства)", "Справочники", None, None, (), (), ("code",), "",
            ("кбк", "глава", "ведомств")),
    Dataset("kbk_csr", "7710568760-KBKCSR", "КБК: целевые статьи расходов", "Справочники", None, None, (), (), ("code",),
            "Значение ищется как подстрока: «D2» — все КЦСР с D2 (нацпроект «Цифровая экономика»)", ("кбк", "целев", "статья")),
    Dataset("kbk_outcome", "7710568760-KBKOUTCOMETYP", "КБК: виды расходов", "Справочники", None, None, (), (), ("code",), "",
            ("кбк", "вид расход")),
    Dataset("kbk_income", "7710568760-KBKINCOMETYP", "КБК: виды доходов", "Справочники", None, None, (), (), ("code",), "",
            ("кбк", "доход")),
    Dataset("kbk_fkr", "7710568760-KBKFKR", "КБК: разделы и подразделы (ФКР)", "Справочники", None, None, (), (), ("code",), "",
            ("кбк", "раздел")),
    Dataset("kosgu", "7710568760-KBKKOSGU", "КОСГУ — классификация операций сектора госуправления", "Справочники", None, None,
            (), (), ("code",), "", ("косгу",)),
)

# Наборы, где лежат записи нескольких бюджетных циклов (проверено по полю informationset.budgetcycle)
_CYCLED = {"budget_exec", "subsidies_fb", "mo_finplan_ba", "mo_finplan_main", "mo_finplan_revenue", "mo_finplan_rzpr",
           "mo_finplan_subsid", "mo_finplan_borrow"}
DATASETS = tuple(replace(d, version_fields=CYCLE) if d.alias in _CYCLED and not d.version_fields else d for d in DATASETS)

# Есть в каталоге портала, но реестровый API отвечает 400 (проверено 02.12.2026): данные только на сайте
UNAVAILABLE: dict[str, str] = {
    "7710568760-OUTLAYNP": "Сведения об исполнении бюджета по национальным проектам (ф.0503117-НП)",
    "7710568760-OBLIGATIONNP": "Сведения о бюджетных обязательствах по национальным проектам (ф.0503128-НП)",
    "7710568760-INFPROVISIONMBT": "Информация о предоставлении МБТ бюджетам субъектов РФ",
    "7710568760-EXPFUNDS": "Отчёт об использовании МБТ из федерального бюджета субъектами РФ",
    "7710568760-REPEXECUTOUTLAY": "Отчёт об исполнении расходов бюджета",
    "7710568760-REPEXECUTINCOME": "Отчёт об исполнении доходов бюджета",
    "7710568760-INFSTATEDEBT": "Сведения о государственном (муниципальном) долге",
    "7710568760-INFGARANT": "Сведения о государственных (муниципальных) гарантиях",
    "7710568760-BUDGETEXECUTIONBALANCE": "Баланс исполнения бюджета",
}

BY_ALIAS = {d.alias: d for d in DATASETS}
BY_ID = {d.id.lower(): d for d in DATASETS}


def resolve(name: str) -> Dataset | None:
    key = (name or "").strip()
    return BY_ALIAS.get(key) or BY_ID.get(key.lower())
