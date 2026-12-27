import os


class Settings:
    def __init__(self) -> None:
        self.llm_base_url = os.environ.get("LLM_BASE_URL", "")
        self.llm_model = os.environ.get("LLM_MODEL", "")
        self.llm_api_key = os.environ.get("LLM_API_KEY", "")
        self.lab_mode = os.environ.get("AGENTSHIELD_LAB_MODE", "0") == "1"
