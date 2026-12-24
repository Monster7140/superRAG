"""Trains the search model on question and passage pairs. Runs as its own process.

Contrastive learning with LoRA: each question is pulled towards its passage and pushed
away from the other passages in the batch and from similar but wrong ones.
"""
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
    import torch.nn.functional as F
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModel, AutoTokenizer

    cfg = json.loads((job / "train.json").read_text(encoding="utf-8"))
    rows = [json.loads(x) for x in open(job / "train.jsonl", encoding="utf-8")]
    torch.manual_seed(7)
    rng = random.Random(7)
    cuda = torch.cuda.is_available()
    dev = "cuda" if cuda else "cpu"
    amp = torch.bfloat16 if cuda and torch.cuda.is_bf16_supported() else torch.float32
    say(stage="Loading the search model", device=torch.cuda.get_device_name(0) if cuda else "CPU")
    tok = AutoTokenizer.from_pretrained(cfg["base"], padding_side="left", local_files_only=True)
    model = AutoModel.from_pretrained(cfg["base"], dtype=torch.float32, local_files_only=True)
    model = get_peft_model(model, LoraConfig(r=cfg["rank"], lora_alpha=cfg["rank"] * 2, lora_dropout=0.05,
                                             target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], task_type="FEATURE_EXTRACTION"))
    model.to(dev).train()

    eos = tok.convert_tokens_to_ids("<|endoftext|>")

    def encode(texts, limit):
        ids = [tok(t, add_special_tokens=False, truncation=True, max_length=limit - 1)["input_ids"] + [eos] for t in texts]
        b = tok.pad({"input_ids": ids}, padding=True, return_tensors="pt").to(dev)
        with torch.autocast(dev, dtype=amp, enabled=amp != torch.float32):
            h = model(**b).last_hidden_state[:, -1]
        return F.normalize(h.float(), dim=-1)

    # Passes the batch through in small pieces, keeping gradients exact, so that large
    # batches (which train search models better) fit on small cards.
    micro = cfg.get("micro", 4)
    bs = min(cfg["batch"], len(rows))
    steps = max(1, math.ceil(len(rows) / bs)) * cfg["epochs"]
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=cfg["lr"], weight_decay=0.01)
    warm = max(1, steps // 10)
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / warm) * max(0.05, 1 - s / steps))
    limit = cfg["max_seq"]
    step, t0 = 0, time.time()
    say(stage="Training", steps=steps)
    for ep in range(cfg["epochs"]):
        rng.shuffle(rows)
        for i in range(0, len(rows), bs):
            batch = rows[i:i + bs]
            if len(batch) < 2:
                continue
            qs = [cfg["query_prefix"] + r["question"] for r in batch]
            ps = [r["passage"] for r in batch]
            neg = [rng.choice(r["negatives"]) for r in batch if r.get("negatives")]
            texts = qs + ps + neg
            state = torch.random.get_rng_state()
            cuda_state = torch.cuda.get_rng_state() if cuda else None
            with torch.no_grad():
                emb = torch.cat([encode(texts[k:k + micro], limit) for k in range(0, len(texts), micro)])
            emb = emb.detach().requires_grad_(True)
            q, p = emb[:len(qs)], emb[len(qs):]
            sim = q @ p.T / 0.05
            same = torch.tensor([[a["passage"] == t and j != k for j, t in enumerate(ps + neg)] for k, a in enumerate(batch)], device=dev)
            loss = F.cross_entropy(sim.masked_fill(same, -1e4), torch.arange(len(qs), device=dev))
            loss.backward()
            torch.random.set_rng_state(state)
            if cuda:
                torch.cuda.set_rng_state(cuda_state)
            for k in range(0, len(texts), micro):
                (encode(texts[k:k + micro], limit) * emb.grad[k:k + micro]).sum().backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad(set_to_none=True)
            step += 1
            left = (time.time() - t0) / step * (steps - step)
            say(step=step, steps=steps, loss=round(float(loss), 4), epoch=ep + 1, left=round(left),
                gpu_mb=torch.cuda.max_memory_allocated() // 2**20 if cuda else 0)
    say(stage="Saving the tuned model")
    model = model.merge_and_unload().to(torch.float16)
    out = job / "merged"
    model.save_pretrained(out, safe_serialization=True)
    tok.save_pretrained(out)
    import shutil
    for extra in ("modules.json", "config_sentence_transformers.json", "1_Pooling"):
        s = Path(cfg["base"]) / extra
        if s.is_dir():
            shutil.copytree(s, out / extra, dirs_exist_ok=True)
        elif s.exists():
            shutil.copy(s, out / extra)
    say(stage="Saved")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
