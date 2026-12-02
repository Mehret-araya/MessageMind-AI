import asyncio
from pathlib import Path

from .classification import ProviderTransientError, ProviderUnavailable


class LocalTransformersProvider:
    provider_name = "local"

    def __init__(
        self,
        model_path: str | Path,
        *,
        max_new_tokens: int = 768,
    ):
        self.model_path = Path(model_path)
        if not self.model_path.is_dir():
            raise ProviderUnavailable("local model directory is unavailable")
        if max_new_tokens < 1:
            raise ValueError("max_new_tokens must be positive")

        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError:
            raise ProviderUnavailable(
                "local model dependencies are not installed"
            ) from None

        try:
            self.tokenizer = AutoTokenizer.from_pretrained(
                str(self.model_path),
                local_files_only=True,
                trust_remote_code=False,
            )
            self.model = AutoModelForCausalLM.from_pretrained(
                str(self.model_path),
                local_files_only=True,
                trust_remote_code=False,
                use_safetensors=True,
            )
            self.model.to("cpu")
            self.model.eval()
        except (OSError, RuntimeError, TypeError, ValueError):
            raise ProviderUnavailable(
                "local pretrained model could not be loaded"
            ) from None

        self._torch = torch
        self.model_name = self.model_path.name
        self.max_new_tokens = max_new_tokens

    async def generate(
        self,
        prompt: str,
        json_schema: dict[str, object],
    ) -> str:
        del json_schema
        try:
            return await asyncio.to_thread(self._generate_sync, prompt)
        except (IndexError, OSError, RuntimeError, TypeError, ValueError):
            raise ProviderTransientError("local model inference failed") from None

    def _generate_sync(self, prompt: str) -> str:
        encoded = self.tokenizer(prompt, return_tensors="pt")
        input_length = encoded["input_ids"].shape[-1]
        with self._torch.inference_mode():
            generated = self.model.generate(
                **encoded,
                max_new_tokens=self.max_new_tokens,
                do_sample=False,
            )
        new_tokens = generated[0][input_length:]
        return self.tokenizer.decode(new_tokens, skip_special_tokens=True)
