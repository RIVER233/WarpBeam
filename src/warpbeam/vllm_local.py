"""Private GUI child for local vLLM. Runs in Linux, including WSL Ubuntu."""
import json
import os
from pathlib import Path, PureWindowsPath
import secrets
import select
import signal
import socket
import subprocess
import sys
import time
from urllib.request import Request, ProxyHandler, build_opener

from . import paddle_vl

ROOT = Path.home() / ".local/share/warpbeam"
HOST = "127.0.0.2"
MODEL = "PaddleOCR-VL-1.8-0.9B"


def local_path(value):
    if os.path.isabs(value):
        return Path(value)
    path = PureWindowsPath(value)
    if not path.is_absolute() or len(path.drive) != 2:
        raise ValueError("Use an absolute path on a local drive")
    return Path(subprocess.check_output(["wslpath", "-u", value], text=True).rstrip("\n"))


def serve():
    binary = ROOT / "vllm/bin/vllm"
    models = ROOT / "models"
    paddle_vl.check_models(models)
    if not binary.is_file():
        raise FileNotFoundError(binary)
    # Never inherit HTTP proxies for local document processing.
    for k in list(os.environ):
        if k.lower() in ("http_proxy", "https_proxy", "all_proxy"):
            del os.environ[k]
    key = secrets.token_hex(32)
    os.environ.update(HF_HUB_OFFLINE="1", VLLM_NO_USAGE_STATS="1", DO_NOT_TRACK="1",
                      VLLM_HOST_IP=HOST, VLLM_WORKER_MULTIPROC_METHOD="spawn",
                      NCCL_SOCKET_IFNAME="lo", GLOO_SOCKET_IFNAME="lo", OMP_NUM_THREADS="4",
                      PATH=str(binary.parent) + os.pathsep + os.environ["PATH"])
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    url = f"http://{HOST}:{port}/v1"
    # Only the owner-provisioned model can supply custom processors, never an input folder.
    cmd = [str(binary), "serve", str(models / paddle_vl.ENGINE), "--trust-remote-code",
           "--served-model-name", MODEL, "--host", HOST, "--port", str(port),
           "--gpu-memory-utilization", "0.55", "--max-model-len", "8192",
           "--max-num-seqs", "4", "--max-num-batched-tokens", "4096", "--enforce-eager",
           "--mm-processor-cache-gb", "0", "--no-enable-prefix-caching"]
    server = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=sys.stderr,
                              env=dict(os.environ, VLLM_API_KEY=key), start_new_session=True)
    try:
        deadline = time.monotonic() + 360
        opener = build_opener(ProxyHandler({}))
        request = Request(url + "/models", headers={"Authorization": "Bearer " + key})
        ready = False
        while server.poll() is None:
            if select.select([sys.stdin], [], [], 1)[0]:
                line = sys.stdin.readline()
                if not line or not ready:
                    return
                source, target = json.loads(line)
                try:
                    paddle_vl.export(local_path(source), local_path(target), models, "gpu:0",
                                     vllm=(url, key, MODEL))
                except Exception:
                    print("WB_ERROR", flush=True)
                else:
                    print("WB_DONE", flush=True)
            elif not ready:
                if time.monotonic() > deadline:
                    return
                try:
                    with opener.open(request, timeout=2) as response:
                        ready = any(m["id"] == MODEL for m in json.load(response)["data"])
                except OSError:
                    continue
                if ready:
                    print("WB_READY", flush=True)
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(server.pid, signal.SIGKILL)
                server.wait()


if __name__ == "__main__":
    serve()
