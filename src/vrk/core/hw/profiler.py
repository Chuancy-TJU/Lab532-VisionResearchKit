"""Hardware & FPGA/edge operator friendliness profiler.

Pure Python stdlib operator auditor. Optional PyTorch (`torch`) is lazy-imported
only inside `profile_torch_model`.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

# (pattern, category, level, note, replacement)
HARDWARE_OPERATOR_RULES: Tuple[Tuple[str, str, str, str, str], ...] = (
    (r"(?:^|\.)(?:conv2d|conv1d|depthwiseconv|linear|dense)$", "compute", "ok",
     "Direct systolic/MAC array mapping on NPU/FPGA.", "Keep 3x3/1x1 kernels with aligned channels."),
    (r"(?:^|\.)(?:relu|relu6|leakyrelu|prelu|hardtanh|clip|clamp)$", "activation", "ok",
     "Trivial comparator/shift implementation in LUT/DSP.", "Fuse into preceding Conv/BN."),
    (r"(?:^|\.)(?:batchnorm2d|batchnorm1d|bn)$", "norm", "ok",
     "Foldable into Conv weights at inference time.", "Ensure static BN folding during export."),
    (r"(?:^|\.)(?:pixelshuffle|pixelunshuffle|avgpool2d|maxpool2d|add|cat|concat|pad|zeropad2d|reflectionpad2d)$", "tensor", "ok",
     "Address-remapping / streaming friendly.", "Avoid excessive runtime copies on edge DDR."),
    (r"(?:^|\.)(?:silu|swish|gelu|sigmoid|tanh|mish|softmax|exp|log|sqrt|rsqrt|pow)$", "nonlinear", "warn",
     "Transcendental/LUT approximation needed on INT8 FPGA/NPU.", "Use piecewise-linear/HardSiLU/HardSigmoid or precomputed LUT."),
    (r"(?:^|\.)(?:layernorm|groupnorm|instancenorm2d|instancenorm|rmsnorm)$", "norm", "warn",
     "Requires global spatial/channel reduction per tile; breaks line-buffer streaming.", "Prefer foldable BatchNorm or local affine scaling."),
    (r"(?:^|\.)(?:upsample|interpolate|convtranspose2d|grid_sample|gridsample)$", "resample", "warn",
     "Bilinear/deformable addressing increases DDR bandwidth or BRAM muxing.", "Prefer PixelShuffle or fixed-factor nearest/2x bilinear."),
    (r"(?:^|\.)(?:fft|rfft|irfft|rfft2|irfft2|fft2|ifft2|dft|idft|stft)$", "spectral", "risk",
     "Global 2D transform requires full-frame buffering; very expensive on streaming FPGA.", "Restrict to small fixed-block DCT/FFT or spatial separable filters."),
    (r"(?:^|\.)(?:multiheadattention|mha|selfattention|scaled_dot_product_attention|transformerencoderlayer)$", "attention", "risk",
     "Quadratic token-mixing & dynamic softmax stress on-chip SRAM.", "Use local windowed attention or fixed-kernel linear attention."),
    (r"(?:^|\.)(?:deformconv2d|modulateddeformconv|deformconv|dcn|nonlocal|einsum|svd|qr|pinv|inverse|solve)$", "dynamic", "risk",
     "Data-dependent gather or matrix decomposition poorly supported by edge compilers.", "Replace with fixed-offset depthwise/dilated convolutions."),
)


def _normalize_op(name: str) -> str:
    return re.sub(r"\s+", "", name).strip().lower()


def audit_operator_list(op_names: Sequence[str]) -> Dict[str, Any]:
    """Classify a list of operator/module names for FPGA/edge deployment friendliness."""
    counts: Dict[str, int] = {}
    for raw in op_names:
        key = str(raw).strip()
        if key:
            counts[key] = counts.get(key, 0) + 1

    ok_ops: List[Dict[str, Any]] = []
    warn_ops: List[Dict[str, Any]] = []
    risk_ops: List[Dict[str, Any]] = []
    unknown_ops: List[Dict[str, Any]] = []

    for raw_name, cnt in sorted(counts.items()):
        norm = _normalize_op(raw_name)
        matched = False
        for pat, category, level, note, replacement in HARDWARE_OPERATOR_RULES:
            if re.search(pat, norm):
                entry = {
                    "op": raw_name,
                    "count": cnt,
                    "category": category,
                    "level": level,
                    "note": note,
                    "replacement": replacement,
                }
                if level == "ok":
                    ok_ops.append(entry)
                elif level == "warn":
                    warn_ops.append(entry)
                else:
                    risk_ops.append(entry)
                matched = True
                break
        if not matched:
            unknown_ops.append({
                "op": raw_name,
                "count": cnt,
                "category": "unknown",
                "level": "unknown",
                "note": "No built-in hardware rule matched; inspect target compiler op table.",
                "replacement": "",
            })

    total_instances = sum(counts.values())
    weighted_penalties = (
        sum(e["count"] for e in warn_ops) * 1.5
        + sum(e["count"] for e in risk_ops) * 4.0
        + sum(e["count"] for e in unknown_ops) * 0.5
    )
    score = 100.0 if total_instances == 0 else max(0.0, round(100.0 - 100.0 * weighted_penalties / max(total_instances * 2.0, 1.0), 1))
    verdict = "friendly" if not risk_ops and score >= 80 else ("moderate" if not risk_ops or score >= 50 else "risky")

    return {
        "total_op_instances": total_instances,
        "unique_ops": len(counts),
        "score": score,
        "verdict": verdict,
        "ok": ok_ops,
        "warn": warn_ops,
        "risk": risk_ops,
        "unknown": unknown_ops,
    }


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
    """Profile Params, hook-based MACs, latency/FPS, peak VRAM, and op friendliness of a PyTorch model."""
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
    leaf_ops: List[str] = []
    handles: List[Any] = []

    def _make_hook(m_name: str):
        def _hook(m: Any, inp: Any, out: Any) -> None:
            nonlocal total_macs
            leaf_ops.append(m_name)
            total_macs += _estimate_module_macs(m, inp, out)
        return _hook

    for mod in model.modules():
        if len(list(mod.children())) == 0:
            handles.append(mod.register_forward_hook(_make_hook(type(mod).__name__)))

    try:
        with torch.no_grad():
            _ = model(x)
    finally:
        for h in handles:
            h.remove()

    # Timing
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
    op_audit = audit_operator_list(leaf_ops)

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
        "op_audit": op_audit,
    }


def format_hw_report_md(report: Dict[str, Any]) -> str:
    """Format either an `audit_operator_list` dict or a `profile_torch_model` dict as Markdown."""
    lines: List[str] = ["# Hardware / Edge Friendliness Report", ""]
    if "params_m" in report:
        lines += [
            f"- Device / dtype: `{report.get('device')}` / `{report.get('dtype')}`",
            f"- Input shape: `{report.get('input_shape')}`",
            f"- Params: **{report.get('params_m'):.4f} M** ({report.get('params', 0):,})",
            f"- MACs (approx): **{report.get('macs_g'):.4f} G**",
            f"- Latency: **{report.get('latency_ms'):.3f} ms** ({report.get('fps') or '-'} FPS)",
        ]
        if report.get("peak_vram_mb") is not None:
            lines.append(f"- Peak VRAM: **{report['peak_vram_mb']:.2f} MB**")
        lines.append("")
        audit = report.get("op_audit", {})
    else:
        audit = report

    lines += [
        f"## Operator Audit — `{str(audit.get('verdict', 'unknown')).upper()}` (score: {audit.get('score', 0)}/100)",
        "",
        f"- Total instances: {audit.get('total_op_instances', 0)} ({audit.get('unique_ops', 0)} unique)",
        f"- Breakdown: ok={len(audit.get('ok', []))}, warn={len(audit.get('warn', []))}, risk={len(audit.get('risk', []))}, unknown={len(audit.get('unknown', []))}",
        "",
    ]
    rows = list(audit.get("risk", [])) + list(audit.get("warn", [])) + list(audit.get("ok", [])) + list(audit.get("unknown", []))
    if rows:
        lines += [
            "| Level | Op | Count | Category | Guidance |",
            "| :--- | :--- | ---: | :--- | :--- |",
        ]
        for r in rows:
            tip = r["note"]
            if r.get("replacement"):
                tip += f" Suggested: {r['replacement']}"
            lines.append(f"| {r['level'].upper()} | `{r['op']}` | {r['count']} | {r['category']} | {tip} |")
    return "\n".join(lines) + "\n"
