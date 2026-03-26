from app_backend.services.service_container import ServiceContainer


def get_container() -> ServiceContainer:
    return ServiceContainer.get_instance()
