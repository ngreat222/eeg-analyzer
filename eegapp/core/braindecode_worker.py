"""Run in the packaged Braindecode interpreter. Exchange only numeric arrays and strings."""
import json
import os
import sys
from importlib.metadata import version


def model_parameters(architecture, n_times):
    if n_times < 4:
        raise ValueError("分段太短，至少需要四个采样点。")
    if architecture == "EEGNet":
        first_pool = min(4, n_times)
        return dict(kernel_length=min(64, n_times), depthwise_kernel_length=min(16, n_times // first_pool),
                    pool1_kernel_size=first_pool, pool2_kernel_size=min(8, n_times // first_pool))
    if architecture == "ShallowFBCSPNet":
        kernel = min(25, max(2, n_times // 3))
        pool = min(75, n_times - kernel + 1)
        return dict(filter_time_length=kernel, pool_time_length=pool, pool_time_stride=min(15, pool))
    if architecture == "Deep4Net":
        # Choose the first compatible geometry, keeping all four temporal blocks.
        for kernel, pool in ((10, 3), (10, 2), (7, 2), (5, 2), (3, 2), (3, 1)):
            length = n_times
            for _ in range(4):
                length = (length - kernel + 1) // pool
            if length >= 1:
                return dict(filter_time_length=kernel, filter_length_2=kernel, filter_length_3=kernel,
                            filter_length_4=kernel, pool_time_length=pool, pool_time_stride=pool)
        raise ValueError("Deep4Net 的四层时间卷积需要至少九个采样点，请使用更长的分段。")
    raise ValueError(f"不支持的 Braindecode 模型：{architecture}")


def run(input_path, output_path):
    import numpy as np
    import torch
    from braindecode.models import EEGNet, ShallowFBCSPNet, Deep4Net

    classes = dict(EEGNet=EEGNet, ShallowFBCSPNet=ShallowFBCSPNet, Deep4Net=Deep4Net)
    with np.load(input_path, allow_pickle=False) as inp:
        x_train = torch.from_numpy(inp["x_train"]).float()
        x_test = torch.from_numpy(inp["x_test"]).float()
        y_train = torch.from_numpy(inp["y_train"]).long()
        name = str(inp["architecture"].item())
        epochs, seed, n_classes = (int(inp[k].item()) for k in ("epochs", "seed", "n_classes"))
        sfreq = float(inp["sfreq"].item())
    torch.set_num_threads(min(4, torch.get_num_threads()))
    torch.manual_seed(seed)
    net_kwargs = model_parameters(name, x_train.shape[2])
    net = classes[name](n_chans=x_train.shape[1], n_times=x_train.shape[2], n_outputs=n_classes,
                        sfreq=sfreq, final_conv_length="auto", **net_kwargs)
    optimizer = torch.optim.Adam(net.parameters(), lr=.001)
    batch_size = 32
    losses = []
    for e in range(epochs):
        net.train()
        total = 0.
        # Balanced chunks avoid singleton batches in the final BatchNorm stage.
        batches = torch.randperm(len(y_train)).tensor_split((len(y_train) + batch_size - 1) // batch_size)
        for indices in batches:
            optimizer.zero_grad(set_to_none=True)
            scores = net(x_train[indices])
            loss = torch.nn.functional.cross_entropy(scores, y_train[indices])
            if not torch.isfinite(loss):
                raise ValueError("训练损失不是有限数值，请检查分段信号量程。")
            loss.backward()
            optimizer.step()
            total += loss.item() * len(indices)
        losses.append(total / len(y_train))
        print(f"{name} 第 {e + 1}/{epochs} 轮，训练损失 {losses[-1]:.4f}", flush=True)
    net.eval()
    with torch.inference_mode():
        scores = torch.cat([net(chunk) for chunk in x_test.split(batch_size)])
        if scores.shape != (len(x_test), n_classes) or not torch.isfinite(scores).all():
            raise ValueError("模型返回的测试结果无效。")
        predictions = scores.argmax(1).cpu().numpy()
    weights = {"weight_" + k:v.detach().cpu().numpy() for k, v in net.state_dict().items()}
    np.savez(output_path, y_pred=predictions, loss=np.array(losses), class_name=type(net).__name__,
             braindecode_version=version("braindecode"), torch_version=str(torch.__version__),
             n_parameters=sum(p.numel() for p in net.parameters() if p.requires_grad),
             params_json=json.dumps(net_kwargs, sort_keys=True), **weights)


def watch_parent(pid):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        api.OpenProcess.restype = wintypes.HANDLE
        api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        api.WaitForSingleObject.restype = wintypes.DWORD
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        parent = api.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if parent:
            try:
                if api.WaitForSingleObject(parent, 0xffffffff) == 0:
                    os._exit(1)
            finally:
                api.CloseHandle(parent)
        elif ctypes.get_last_error() == 87:  # Process already exited.
            os._exit(1)
    else:
        import time
        while os.getppid() == pid:
            time.sleep(.5)
        os._exit(1)


if __name__ == "__main__":
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    if "BIAP_PARENT_PID" in os.environ:
        from threading import Thread
        Thread(target=watch_parent, args=(int(os.environ["BIAP_PARENT_PID"]),), daemon=True).start()
    run(*sys.argv[1:])
