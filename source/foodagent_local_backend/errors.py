from __future__ import annotations


SAFE_MESSAGES = {
    "browser_not_running": (
        "Не найдено подготовленное окно Купера. Откройте его и попробуйте ещё раз."
    ),
    "kuper_tab_not_ready": (
        "Откройте Магнит Экспресс в подготовленном окне Купера и "
        "попробуйте ещё раз."
    ),
    "wrong_store": (
        "В Купере открыт другой магазин. Откройте Магнит Экспресс для нужного "
        "адреса и попробуйте ещё раз."
    ),
    "protection_check": (
        "Купер просит подтвердить, что вы не робот. Пройдите проверку в "
        "подготовленном окне Купера, затем запустите подбор ещё раз."
    ),
    "catalog_unavailable": (
        "Не удалось получить товары из магазина. Попробуйте ещё раз немного позже."
    ),
    "ai_unavailable": (
        "Не удалось сравнить товары. Попробуйте ещё раз немного позже."
    ),
    "ai_provider_not_enabled": (
        "Локальное сравнение товаров не включено. Проверьте настройки "
        "FoodAgent и запустите подбор снова."
    ),
    "no_suitable_product": (
        "Не удалось подобрать подходящий товар для одной или нескольких строк."
    ),
    "safety_constraint_requires_manual_check": (
        "Для запроса с медицинским ограничением автоматический подбор "
        "остановлен. Проверьте товар вручную."
    ),
    "job_in_progress": (
        "Другой список уже рассчитывается. Дождитесь его завершения или отмените."
    ),
    "request_conflict": (
        "Список изменился после предыдущей попытки. Проверьте его и "
        "запустите подбор ещё раз."
    ),
    "clarification_conflict": (
        "Этот вариант ответа больше нельзя применить. Обновите состояние списка."
    ),
    "clarification_expired": (
        "Время ожидания ответа истекло. Запустите подбор ещё раз."
    ),
    "internal_error": (
        "Не удалось подготовить список. Попробуйте ещё раз."
    ),
}


class SafeBackendError(RuntimeError):
    def __init__(
        self,
        code: str,
        *,
        needs_user_action: bool = False,
    ) -> None:
        self.code = code if code in SAFE_MESSAGES else "internal_error"
        self.needs_user_action = needs_user_action
        super().__init__(SAFE_MESSAGES[self.code])


class JobInProgressError(SafeBackendError):
    def __init__(self) -> None:
        super().__init__("job_in_progress")


class RequestConflictError(SafeBackendError):
    def __init__(self) -> None:
        super().__init__("request_conflict")


class JobNotFoundError(SafeBackendError):
    def __init__(self) -> None:
        super().__init__("internal_error")


class ClarificationConflictError(SafeBackendError):
    def __init__(self, code: str = "clarification_conflict") -> None:
        super().__init__(
            code if code == "clarification_expired" else "clarification_conflict"
        )


class PipelineCancelled(RuntimeError):
    pass
