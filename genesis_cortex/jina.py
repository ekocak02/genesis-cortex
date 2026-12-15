"""Opt-in Jina Embeddings V5 Omni Nano text retrieval with an existing local CUDA model."""

import json
from pathlib import Path


class GPUEncoder:
    """Encode with trusted local model code. Install CUDA PyTorch, Transformers and NumPy separately."""

    def __init__(self, model_dir, *, trust_local_code=False):
        if trust_local_code is not True:
            raise ValueError("Jina requires explicit consent to run trusted local model code")
        try:
            directory = Path(model_dir).resolve(strict=True)
            config_path = directory / "config.json"
            if not directory.is_dir() or not config_path.is_file():
                raise ValueError("A complete local Jina model directory is required")
            with config_path.open(encoding="utf-8") as stream:
                config = json.load(stream)
            auto_map = config.get("auto_map", {})
            if any("--" in target for field in auto_map.values()
                   for target in (field if isinstance(field, list) else [field]) if isinstance(target, str)):
                raise ValueError("Model code must be available in the local directory")
        except (OSError, TypeError, AttributeError, RecursionError):
            raise ValueError("A complete local Jina model directory is required") from None

        try:
            import numpy
            import torch
            from transformers import AutoModel
        except ImportError:
            raise ValueError("Jina requires local NumPy, Transformers and CUDA PyTorch installations") from None

        if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
            raise ValueError("Jina requires exactly one visible CUDA device")
        model = AutoModel.from_pretrained(str(directory), trust_remote_code=True, local_files_only=True,
                                         task="retrieval", modality="text", dtype=torch.float16)
        model.eval().half().to("cuda:0")
        model.tokenizer.padding_side = "right"
        if not all(parameter.is_cuda and (not parameter.is_floating_point() or parameter.dtype == torch.float16)
                   for parameter in model.parameters()):
            raise ValueError("Jina requires CUDA model parameters and FP16 floating-point weights")
        torch.cuda.synchronize()
        self._model, self._torch, self._numpy = model, torch, numpy

    def encode(self, texts, prefix):
        if prefix not in ("query: ", "passage: ") or type(texts) is not list or not all(
                type(text) is str and text.strip() for text in texts):
            raise ValueError("Invalid Jina text batch or prefix")
        prompt = "query" if prefix == "query: " else "document"
        result = []
        with self._torch.inference_mode():
            for offset in range(0, len(texts), 4):
                batch = texts[offset:offset + 4]
                tensor = self._model.encode(batch, task="retrieval", prompt_name=prompt, max_length=512)
                if not tensor.is_cuda or tuple(tensor.shape) != (len(batch), 768):
                    raise ValueError("Invalid Jina CUDA embeddings")
                array = tensor.float().cpu().numpy()
                if (not self._numpy.isfinite(array).all()
                        or not self._numpy.allclose(self._numpy.linalg.norm(array, axis=1), 1, atol=0.005)):
                    raise ValueError("Invalid Jina embedding norm")
                result.extend(array)
        return result
