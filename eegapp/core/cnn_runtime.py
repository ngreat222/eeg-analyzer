"""Launch the local Braindecode training interpreter from the desktop process."""
from collections import deque
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

from ..compat import resource_path


def training_python():
    configured = os.environ.get("BIAWWT_BRAIN_PYTHON") or os.environ.get("BIAP_BRAIN_PYTHON")
    if configured:
        path = Path(configured).expanduser()
        if not path.is_file():
            raise ValueError(f"找不到配置的 Braindecode 解释器：{path}")
        return path.resolve()
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).parent / "brain-runtime"
        path = root / ("python.exe" if os.name == "nt" else "bin/python3")
        if path.is_file():
            return path
        raise RuntimeError("这份安装包缺少本地 Braindecode 运行库。请安装包含神经网络的版本，"
                           "或将 BIAWWT_BRAIN_PYTHON 指向已安装 Braindecode 的 Python。")
    return Path(sys.executable)


def run_model(x_train, y_train, x_test, *, architecture, epochs, seed, sfreq, n_classes, log):
    python = training_python()
    worker = Path(resource_path("eegapp", "core", "braindecode_worker.py"))
    if not worker.is_file():
        raise RuntimeError("缺少本地 CNN 训练程序，请重新安装此版本。")
    with TemporaryDirectory(prefix="biap-cnn-") as tmp:
        source = Path(tmp) / "training.npz"
        target = Path(tmp) / "result.npz"
        np.savez(source, x_train=np.asarray(x_train, dtype=np.float32), y_train=np.asarray(y_train, dtype=np.int64),
                 x_test=np.asarray(x_test, dtype=np.float32), architecture=architecture, epochs=epochs, seed=seed,
                 sfreq=sfreq, n_classes=n_classes)
        command = [str(python), "-I", "-u", "-X", "utf8", str(worker), str(source), str(target)]
        log(f"正在本机训练 Braindecode {architecture}，训练 {len(x_train)} 个试次，测试 {len(x_test)} 个试次")
        env = {**os.environ, "BIAP_PARENT_PID": str(os.getpid()), "HF_HUB_OFFLINE": "1"}
        with subprocess.Popen(command, cwd=tmp, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as process:
            tail = deque(maxlen=8)
            try:
                for line in process.stdout:
                    line = line.strip()
                    if line:
                        tail.append(line)
                        log(line)
                code = process.wait()
            finally:
                if process.poll() is None:
                    process.kill()
            if code:
                detail = "\n".join(tail)
                if "No module named 'braindecode'" in detail or "No module named 'torch'" in detail:
                    raise RuntimeError("当前训练环境未安装 Braindecode 或 PyTorch，请安装脑电网络运行库。")
                raise RuntimeError(f"{architecture} 训练中止。\n{detail or f'进程退出码 {code}'}")
        with np.load(target, allow_pickle=False) as archive:
            result = {key: archive[key] for key in archive.files}
        if result.get("y_pred", np.empty(0)).shape != (len(x_test),):
            raise ValueError("模型返回的预测数量与测试试次数不一致。")
        return result
