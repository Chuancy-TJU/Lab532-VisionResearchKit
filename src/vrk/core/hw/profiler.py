"""PyTorch model profiling utilities (Params, MACs, latency, FPS, peak VRAM).

Optional PyTorch (`torch`) is lazy-imported only inside `profile_torch_model`.
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional, Sequence


def _estimate_module_macs(mod: Any, inputs: Any, output: Any) -> int:
    """Zero-dependency MAC estimate for common PyTorch leaf layers."""
    cls_name = type(mod).__name__
    if cls_name == "Conv2d" and hasattr(output, "shape") and len(output.shape) == 4:
        b, c_out, h_out, w_out = output.shape
        kh, kw = mod.kernel_size
        c_in = mod.in_channels
        groups = mod.groups
        return int(b * c_out * h_out * w_out * (c_in // groups) * kh * kw)
    if cls_name == "ConvTranspose2d" and hasattr(output, "shape") and len(output.shape) == 4:
        b, c_out, h_out, w_out = output.shape
        kh, kw = mod.kernel_size
        c_in = mod.in_channels
        groups = mod.groups
        return int(b * c_out * h_out * w_out * (c_in // groups) * kh * kw)
    if cls_name == "Conv1d" and hasattr(output, "shape") and len(output.shape) == 3:
        b, c_out, l_out = output.shape
        k = mod.kernel_size[0]
        return int(b * c_out * l_out * (mod.in_channels // mod.groups) * k)
    if cls_name == "Linear" and hasattr(output, "shape") and hasattr(output, "numel"):
        out_features = int(mod.out_features)
        in_features = int(mod.in_features)
        num_tokens = int(output.numel() // max(out_features, 1))
        return int(num_tokens * in_features * out_features)
    if cls_name in ("BatchNorm2d", "LayerNorm", "GroupNorm", "InstanceNorm2d") and hasattr(output, "numel"):
        return int(output.numel() * 2)
    return 0


def profile_torch_model(
    model: Any,
    input_shape: Sequence[int] = (1, 3, 256, 256),
    *,
    device: str = "cpu",
    warmup: int = 2,
    runs: int = 5,
    dtype: Optional[str] = None,
) -> Dict[str, Any]:
    """Profile Params, hook-based MACs, latency/FPS, and peak VRAM of a PyTorch model."""
    try:
        import torch  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "PyTorch is required for `profile_torch_model` (install extra: `[torch]`)."
        ) from exc

    dev = torch.device(device)
    model = model.to(dev)
    model.eval()
    target_dtype = torch.float32
    if dtype == "fp16":
        target_dtype = torch.float16
    elif dtype == "bf16":
        target_dtype = torch.bfloat16

    x = torch.randn(*input_shape, device=dev, dtype=target_dtype)
    if target_dtype != torch.float32:
        model = model.to(dtype=target_dtype)

    params = sum(int(p.numel()) for p in model.parameters())
    trainable_params = sum(int(p.numel()) for p in model.parameters() if p.requires_grad)

    total_macs = 0
    handles = []

    def _hook(m: Any, inp: Any, out: Any) -> None:
        nonlocal total_macs
        total_macs += _estimate_module_macs(m, inp, out)

    for mod in model.modules():
        if len(list(mod.children())) == 0:
            handles.append(mod.register_forward_hook(_hook))

    try:
        with torch.no_grad():
            _ = model(x)
    finally:
        for h in handles:
            h.remove()

    is_cuda = dev.type == "cuda" and torch.cuda.is_available()
    peak_vram_mb: Optional[float] = None
    with torch.no_grad():
        for _ in range(max(0, warmup)):
            _ = model(x)
        if is_cuda:
            torch.cuda.synchronize(dev)
            torch.cuda.reset_peak_memory_stats(dev)
        t0 = time.perf_counter()
        n_runs = max(1, runs)
        for _ in range(n_runs):
            _ = model(x)
        if is_cuda:
            torch.cuda.synchronize(dev)
            peak_vram_mb = round(torch.cuda.max_memory_allocated(dev) / (1024.0 * 1024.0), 2)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0 / n_runs

    fps = (1000.0 / elapsed_ms) if elapsed_ms > 0 else None

    return {
        "device": str(dev),
        "dtype": str(target_dtype).replace("torch.", ""),
        "input_shape": [int(s) for s in input_shape],
        "params": params,
        "params_m": round(params / 1e6, 4),
        "trainable_params": trainable_params,
        "macs": total_macs,
        "macs_g": round(total_macs / 1e9, 4),
        "latency_ms": round(elapsed_ms, 3),
        "fps": round(fps, 2) if fps is not None else None,
        "peak_vram_mb": peak_vram_mb,
    }


def format_hw_report_md(report: Dict[str, Any]) -> str:
    """Format a `profile_torch_model` report dict as Markdown."""
    lines = [
        "# Model Efficiency Profile",
        "",
        f"- Device / dtype: `{report.get('device')}` / `{report.get('dtype')}`",
        f"- Input shape: `{report.get('input_shape')}`",
        f"- Params: **{float(report.get('params_m', 0.0)):.4f} M** ({report.get('params', 0):,})",
        f"- MACs (approx): **{float(report.get('macs_g', 0.0)):.4f} G**",
        f"- Latency: **{float(report.get('latency_ms', 0.0)):.3f} ms** ({report.get('fps') or '-'} FPS)",
    ]
    if report.get("peak_vram_mb") is not None:
        lines.append(f"- Peak VRAM: **{float(report['peak_vram_mb']):.2f} MB**")
    return "\n".join(lines) + "\n"
