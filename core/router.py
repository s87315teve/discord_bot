"""
Service Router - 決定把訊息交給哪個 Service 處理

路由策略：
  1. 根據已註冊服務的 description 動態組 prompt，呼叫 LLM 分類
  2. 找到對應 service 呼叫 handle()
  3. 找不到時 fallback 到 default service
  4. LLM 呼叫失敗自動 retry 一次
"""
import asyncio
import json
import logging
from services.base_service import BaseService, ServiceResult

logger = logging.getLogger(__name__)


class ServiceRouter:
    def __init__(self):
        self._services: dict[str, BaseService] = {}
        self._default_service: str | None = None
        self._llm = None

    def set_llm(self, llm) -> None:
        """注入 LLM 實例，用於 intent 分類。"""
        self._llm = llm

    def register(self, service: BaseService, default: bool = False) -> None:
        """
        註冊一個 service。

        Args:
            service: BaseService 的子類別實例
            default: 設為 True 則此 service 作為預設 fallback
        """
        self._services[service.name] = service
        if default:
            self._default_service = service.name
        logger.info("✅ 已註冊服務：%s（intents: %s）", service.name, service.intents)

    def get_service(self, name: str) -> BaseService | None:
        return self._services.get(name)

    async def route(
        self, user_id: int, content: str, context: dict | None = None
    ) -> ServiceResult:
        """
        路由訊息到合適的 service。
        先用 LLM 分類 intent，再找對應 service；找不到則 fallback 到 default。
        """
        service_name = await self._classify(content)

        service = self._services.get(service_name)
        if not service:
            service_name = self._default_service
            service = self._services.get(service_name) if service_name else None

        if not service:
            logger.error("找不到可用的 service")
            return ServiceResult(reply="抱歉，找不到對應的功能，請稍後再試。")

        return await service.handle(user_id, content, context)

    def _build_classify_prompt(self) -> str:
        """根據已註冊服務的 description 動態組分類 prompt。"""
        lines = [
            "你是一個意圖分類器，根據用戶訊息判斷屬於哪種服務，只回覆合法 JSON。",
            "",
            "服務分類：",
        ]
        service_names = []
        for name, service in self._services.items():
            if service.description:
                lines.append(f'- "{name}"：{service.description}')
                service_names.append(f'"{name}"')

        options = " | ".join(service_names)
        lines.append(f'\n只回覆：{{"service": {options}}}')
        return "\n".join(lines)

    async def _classify(self, content: str) -> str:
        """呼叫 LLM 分類訊息屬於哪個 service，失敗時 retry 一次，仍失敗則回傳 default。"""
        if not self._llm:
            return self._default_service or "unknown"

        prompt = self._build_classify_prompt()
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": content},
        ]

        for attempt in range(2):
            try:
                raw = await self._llm.chat(messages, json_mode=True)
                result = json.loads(raw)
                service = result.get("service", "chat")
                logger.debug("Intent 分類：%r → %s", content[:30], service)
                return service
            except Exception as e:
                if attempt == 0:
                    logger.warning("Intent 分類失敗，重試中：%s", e)
                    await asyncio.sleep(1)
                else:
                    logger.warning("Intent 分類重試失敗，使用 default：%s", e)

        return self._default_service or "chat"
