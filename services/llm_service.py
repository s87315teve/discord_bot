"""
LLM 服務封裝 - 支援任何 OpenAI 格式的 API
（OpenAI、Azure OpenAI、Ollama、vLLM、Groq、Together AI…等）
"""
from openai import AsyncOpenAI
from config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL


class LLMService:
    def __init__(self):
        self.client = AsyncOpenAI(
            api_key=LLM_API_KEY,
            base_url=LLM_BASE_URL,
        )
        self.model = LLM_MODEL

    async def chat(
        self,
        messages: list[dict],
        json_mode: bool = False,
        temperature: float = 0.3,
    ) -> str:
        """
        呼叫 LLM，回傳純字串。

        Args:
            messages: OpenAI 格式的對話訊息 [{"role": ..., "content": ...}]
            json_mode: 若 True，強制 LLM 以 JSON 格式回覆（需要模型支援）
            temperature: 溫度，記帳解析用低溫以確保穩定輸出
        """
        kwargs: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        response = await self.client.chat.completions.create(**kwargs)
        return response.choices[0].message.content or ""
