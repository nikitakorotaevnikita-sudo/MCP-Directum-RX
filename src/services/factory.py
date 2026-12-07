from dataclasses import dataclass
from datetime import tzinfo

import httpx

from src.services.action_items import ActionItemService
from src.services.case_files import CaseFilesService
from src.services.admin_access import AdminAccessService
from src.services.citizen_request_analytics import CitizenRequestAnalyticsService
from src.services.citizen_answers import CitizenAnswersService
from src.services.content_search import ContentSearchService
from src.services.citizen_requests import CitizenRequestService
from src.services.department_discipline import DepartmentDisciplineService
from src.services.assignments import AssignmentsService
from src.services.current_user import CurrentUserService
from src.services.directum_client import DirectumClient
from src.services.discipline_analytics import DisciplineAnalyticsService
from src.services.document_control import DocumentControlService
from src.services.document_create import DocumentCreateService
from src.services.document_relations import DocumentRelationsService
from src.services.document_search import DocumentSearchService
from src.services.document_text import DocumentTextService
from src.services.legal_acts import LegalActsService
from src.services.qa_search import QASearchService
from src.services.resolution_history import ResolutionHistoryService
from src.services.rx_methods import RxMethodsService
from src.services.subordination import SubordinationService
from src.services.meetings import MeetingsService


@dataclass
class DirectumServices:
    """Сервисы Directum RX, собранные поверх одного клиента с одними кредами."""

    client: DirectumClient
    current_user: CurrentUserService
    assignments: AssignmentsService
    action_items: ActionItemService
    meetings: MeetingsService
    discipline: DisciplineAnalyticsService
    admin_access: AdminAccessService
    document_search: DocumentSearchService
    document_text: DocumentTextService
    qa_search: QASearchService
    rx_methods: RxMethodsService
    citizen_requests: CitizenRequestService
    citizen_request_analytics: CitizenRequestAnalyticsService
    subordination: SubordinationService
    department_discipline: DepartmentDisciplineService
    legal_acts: LegalActsService
    document_control: DocumentControlService
    resolution_history: ResolutionHistoryService
    # Запрос идёт под служебной учёткой, а не под пользователем чата: «я / me» — это она.
    document_create: DocumentCreateService | None = None
    citizen_answers: CitizenAnswersService | None = None
    content_search: ContentSearchService | None = None
    document_relations: DocumentRelationsService | None = None
    case_files: CaseFilesService | None = None
    service_account: bool = False
    # Отпечаток кредов текущего запроса (привязка токена подтверждения записи) и обезличенный id для аудита.
    credentials_fingerprint: str = ""
    usage_id: str | None = None

    def close(self) -> None:
        self.client.close()


def build_directum_services(
    base_url: str,
    auth_token: str,
    timeout: float = 30.0,
    transport: httpx.BaseTransport | None = None,
    tz: tzinfo | None = None,
    grant_rights_guid: str | None = None,
    process_task_types: set[str] | None = None,
) -> DirectumServices:
    client = DirectumClient(base_url, auth_token, timeout, transport=transport)
    current_user = CurrentUserService(client, auth_token)
    action_items = ActionItemService(client)
    discipline = DisciplineAnalyticsService(client, action_items)
    document_text = DocumentTextService(client)
    qa_search = QASearchService(client)
    relations = DocumentRelationsService(client, tz=tz)
    return DirectumServices(
        client=client,
        current_user=current_user,
        assignments=AssignmentsService(client, current_user, tz=tz),
        action_items=action_items,
        meetings=MeetingsService(client, current_user),
        discipline=discipline,
        admin_access=AdminAccessService(client, current_user),
        document_search=DocumentSearchService(client, action_items, tz=tz),
        document_text=document_text,
        qa_search=qa_search,
        rx_methods=RxMethodsService(client, tz=tz),
        citizen_requests=CitizenRequestService(client, tz=tz),
        citizen_request_analytics=CitizenRequestAnalyticsService(client, tz=tz),
        subordination=SubordinationService(client, current_user),
        department_discipline=DepartmentDisciplineService(discipline),
        legal_acts=LegalActsService(client, tz=tz, relations=relations),
        document_control=DocumentControlService(client, tz=tz),
        resolution_history=ResolutionHistoryService(client, tz=tz),
        document_create=DocumentCreateService(client, tz=tz, grant_rights_guid=grant_rights_guid,
                                              process_task_types=process_task_types),
        citizen_answers=CitizenAnswersService(client, document_text, tz=tz),
        content_search=ContentSearchService(client, document_text, qa_search, tz=tz),
        document_relations=relations,
        case_files=CaseFilesService(client),
    )
