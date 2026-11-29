"""Exercise each official architecture inside the redistributable CPU runtime."""
import importlib.metadata as metadata
import json
from pathlib import Path
import sys

import torch
from braindecode.models import Deep4Net, EEGNet, ShallowFBCSPNet


def main():
    root = Path(sys.executable).resolve().parent
    assert sys.flags.isolated and sys.version_info[:2] == (3, 13) and torch.version.cuda is None
    assert Path(torch.__file__).resolve().is_relative_to(root)
    assert (root / "LICENSE.txt").is_file()
    torch.set_num_threads(1)
    torch.manual_seed(23)
    x = torch.randn(4, 4, 1000)
    y = torch.tensor([0, 1, 0, 1])
    models = {}
    for model in (EEGNet, ShallowFBCSPNet, Deep4Net):
        assert model.__module__.startswith("braindecode.models.")
        network = model(n_chans=4, n_outputs=2, n_times=x.shape[-1], sfreq=128)
        optimizer = torch.optim.SGD(network.parameters(), lr=.01)
        logits = network(x)
        assert logits.shape == (4, 2)
        loss = torch.nn.functional.cross_entropy(logits, y)
        assert torch.isfinite(loss).item()
        loss.backward()
        parameter = next(p for p in network.parameters() if p.grad is not None and p.grad.abs().sum().item() > 0)
        original = parameter.detach().clone()
        optimizer.step()
        assert not torch.equal(parameter, original)
        models[model.__name__] = {"class": model.__module__ + "." + model.__name__,
                                  "training_loss": loss.item()}
    packages = {}
    for distribution in metadata.distributions():
        name = distribution.metadata["Name"]
        if not Path(distribution.locate_file("")).resolve().is_relative_to(root):
            raise RuntimeError(f"Runtime package outside the distribution: {name}")
        packages[name] = distribution.version
    print(json.dumps({"python": sys.version.split()[0], "packages": dict(sorted(packages.items())), "models":models}))


if __name__ == "__main__":
    main()
