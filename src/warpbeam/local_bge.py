"""Optional English CPU embedding provider. Supply pinned model files locally."""
from hashlib import sha256
from pathlib import Path
from time import perf_counter
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

WEIGHTS = "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35"
TOKENIZER = "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"


class BGE:
    label = "bge-small-en-v1.5"
    model = label + ":" + WEIGHTS + ":" + TOKENIZER + ":cls512:instruction-v1"
    dimension = 384

    def __init__(self, folder):
        folder = Path(folder)
        for f, digest in (("bge.onnx", WEIGHTS), ("tokenizer.json", TOKENIZER)):
            if sha256((folder / f).read_bytes()).hexdigest() != digest:
                raise ValueError("Unexpected model")
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(max_length=512)
        self.tok.no_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 6
        options.inter_op_num_threads = 1
        self.net = ort.InferenceSession(str(folder / "bge.onnx"), options, providers=["CPUExecutionProvider"])
        self.seconds = 0.
        self.count = 0

    def encode(self, texts, *, role):
        start = perf_counter()
        prefix = "Represent this sentence for searching relevant passages: " if role == "query" else ""
        ids = [v.ids for v in self.tok.encode_batch([prefix + t for t in texts])]
        order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
        output = [None] * len(ids)
        for lo in range(0, len(order), 12):
            batch = order[lo:lo+12]
            width = max(len(ids[i]) for i in batch)
            x = np.array([ids[i] + [0]*(width-len(ids[i])) for i in batch], dtype=np.int64)
            states, = self.net.run(None, dict(input_ids=x, attention_mask=(x != 0).astype(np.int64),
                                              token_type_ids=np.zeros_like(x)))
            for j, i in enumerate(batch):
                output[i] = states[j, 0].tolist()
        self.seconds += perf_counter() - start
        self.count += len(ids)
        return output
