"""Trains a LoRA adapter for the answer model. Runs as its own process."""
import json
import math
import random
import sys
import time
from pathlib import Path


def say(**kw):
    print("@@" + json.dumps(kw), flush=True)


def main(job: Path):
    say(stage="Loading PyTorch")
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer

    cfg = json.loads((job / "train.json").read_text(encoding="utf-8"))
    rows = [json.loads(x) for x in open(job / "train.jsonl", encoding="utf-8")]
    torch.manual_seed(7)
    rng = random.Random(7)
    cuda = torch.cuda.is_available()
    dev = "cuda" if cuda else "cpu"
    bf16 = cuda and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if bf16 or not cuda else torch.float16
    say(stage="Loading the answer model", device=torch.cuda.get_device_name(0) if cuda else "CPU")
    tok = AutoTokenizer.from_pretrained(cfg["base"], local_files_only=True)
    kw = {"dtype": dtype, "local_files_only": True}
    if cfg.get("four_bit"):
        if not cuda:
            raise RuntimeError("4-bit training needs an NVIDIA GPU")
        from transformers import BitsAndBytesConfig
        kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
                                                       bnb_4bit_compute_dtype=dtype)
        kw["device_map"] = {"": 0}
    AutoConfig.from_pretrained(cfg["base"], local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(cfg["base"], **kw)
    if not cfg.get("four_bit"):
        model.to(dev)
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    # Only layers that exist in every model family that the app supports.
    names = {n.split(".")[-1] for n, m in model.named_modules() if isinstance(m, torch.nn.Linear) or "Linear" in type(m).__name__}
    targets = [t for t in ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj") if t in names]
    model = get_peft_model(model, LoraConfig(r=cfg["rank"], lora_alpha=cfg["rank"] * 2, lora_dropout=0.05, target_modules=targets, task_type="CAUSAL_LM"))
    for p in model.parameters():
        if p.requires_grad:
            p.data = p.data.float()
    model.train()

    data, dropped = [], 0
    for r in rows:
        m = r["messages"]
        full = tok.apply_chat_template(m, tokenize=False, enable_thinking=False)
        head = tok.apply_chat_template(m[:-1], tokenize=False, add_generation_prompt=True, enable_thinking=False)
        tail = m[-1]["content"] + (tok.eos_token or "")
        if full.startswith(head):
            tail = full[len(head):]
        a = tok(head, add_special_tokens=False)["input_ids"]
        b = tok(tail, add_special_tokens=False)["input_ids"]
        if len(a) + len(b) > cfg["max_seq"]:
            dropped += 1
            continue
        data.append((a + b, [-100] * len(a) + b))
    if len(data) < 4:
        raise RuntimeError("Too few examples fit into the longest example size. Raise 'Longest example' in the settings.")
    say(stage="Training", examples=len(data), dropped=dropped)

    bs, ga = cfg["batch"], cfg["accum"]
    per_epoch = math.ceil(len(data) / (bs * ga))
    steps = per_epoch * cfg["epochs"]
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=cfg["lr"], weight_decay=0.0)
    warm = max(1, steps // 10)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / warm) * max(0.05, 1 - s / steps))
    scaler = torch.amp.GradScaler("cuda", enabled=cuda and not bf16)
    pad = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
    step, t0 = 0, time.time()
    for ep in range(cfg["epochs"]):
        rng.shuffle(data)
        for i in range(0, len(data), bs * ga):
            group = data[i:i + bs * ga]
            n_tok = sum(sum(x != -100 for x in y) for _, y in group)
            total = 0.0
            for k in range(0, len(group), bs):
                part = group[k:k + bs]
                w = max(len(x) for x, _ in part)
                ids = torch.tensor([x + [pad] * (w - len(x)) for x, _ in part], device=dev)
                lab = torch.tensor([y + [-100] * (w - len(y)) for _, y in part], device=dev)
                att = torch.tensor([[1] * len(x) + [0] * (w - len(x)) for x, _ in part], device=dev)
                keep = int((lab != -100).any(0).nonzero()[0])  # logits only where they are needed: saves memory
                with torch.autocast(dev, dtype=dtype):
                    logits = model(input_ids=ids, attention_mask=att, logits_to_keep=w - keep + 1).logits
                tgt = lab[:, keep:]
                loss = torch.nn.functional.cross_entropy(logits[:, :-1].float().reshape(-1, logits.size(-1)), tgt.reshape(-1), ignore_index=-100, reduction="sum") / n_tok
                scaler.scale(loss).backward()
                total += float(loss)
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
            scaler.step(opt)
            scaler.update()
            sched.step()
            opt.zero_grad(set_to_none=True)
            step += 1
            left = (time.time() - t0) / step * (steps - step)
            say(step=step, steps=steps, loss=round(total, 4), epoch=ep + 1, left=round(left),
                gpu_mb=torch.cuda.max_memory_allocated() // 2**20 if cuda else 0)
    say(stage="Saving the adapter")
    model.save_pretrained(job / "adapter", safe_serialization=True)
    say(stage="Saved")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
