"""Optional CPU adapter for mcp.Session(..., discovery=True, scorer=LocalScorer(path)).
Install tokenizers and onnxruntime separately. Only load trusted local model files.
"""
from pathlib import Path


class LocalScorer:
    def __init__(self, folder):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        root = Path(folder)
        self.tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.model = ort.InferenceSession(str(root / "model_quint8_avx2.onnx"), options,
                                          providers=["CPUExecutionProvider"])

    def __call__(self, query, snippets):
        import numpy as np
        scores = []
        for start in range(0, len(snippets), 8):
            batch = self.tokenizer.encode_batch([(query, s) for s in snippets[start:start+8]])
            inputs = {name: np.asarray([getattr(e, field) for e in batch], dtype=np.int64)
                      for name, field in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                          ("token_type_ids", "type_ids"))}
            scores.extend(self.model.run(None, inputs)[0].reshape(-1).tolist())
        return scores
